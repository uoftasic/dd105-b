"""
DD105-B reference environment: the router's register layer, on pyuvm 5.0.0.

  RouterRegs          the register model: router-spec.md's "Register map"
  ApbRegAdapter       register operations to ApbItems and back
  RouterRegPredictor  keeps the model's mirror in step with every transfer
                      the APB monitor sees, and checks every read
  RegResetSeq         every register read straight after a reset
  RegBitBashSeq       every bit of every register written both ways and read back

pyuvm 5.0.0 has the model, the map, the adapter, auto-predict, check-on-read
and a register's mirror() and update(), but its uvm_reg_predictor can't be
made (its constructor raises), and it has none of SystemVerilog
UVM's built-in register sequences. So this file has the course's own
predictor and the two sequences, which take the place of uvm_reg_predictor,
uvm_reg_hw_reset_seq and uvm_reg_bit_bash_seq. Lab 06 has students write
all three. Auto-predict stays off: it would see only the model's own
operations, and the predictor sees every transfer on the bus.

Four pyuvm habits shape the model:

  - A map finds a register by its address (get_reg_by_offset()) only once
    the block is locked, so RouterRegs calls lock_model() when every
    register is in the map.
  - A map refuses a write through the model to a register added with
    rights "RO". The router takes writes to ID and LEVEL and ignores them,
    and the bit bash checks that, so every register is added "RW"; each
    field's own policy says what a write does to it.
  - A register's reset() puts its fields back to their reset values, and
    also releases the lock that its read() and write() hold (in
    SystemVerilog UVM a reset kills the operation that holds it). In pyuvm
    the operation goes on, and raises RuntimeError when it ends and releases
    the lock again. The router can be reset in the middle of a transfer, so
    the mirror is reset field by field (reset_mirror()).
  - A volatile field's get_mirrored_value() logs a warning on the RegModel
    logger every time it is called, so the checks here take the mirror of
    the fields that aren't volatile (mirrored()), the only bits they compare.

This file imports nothing that needs the course venv, so the graders'
register-model check (labs/common/regcheck.py) builds RouterRegs with the
image's own Python.
"""

import logging
import random

from pyuvm import (uvm_access_e, uvm_component, uvm_door_e, uvm_endianness_e, uvm_predict_e,
                   uvm_reg, uvm_reg_adapter, uvm_reg_block, uvm_reg_field, uvm_sequence,
                   uvm_status_e)

from apb_agent import ApbItem
from router_common import Fwd

# name, address, [(field, lsb, size, access, volatile, reset)]
REGISTERS = [
    ("ID", 0x00, [("ID", 0, 32, "RO", False, 0xD105_0001)]),
    ("CTRL", 0x04, [("EN", 0, 1, "RW", False, 0)]),
    ("STATUS", 0x08, [("NOROUTE", 0, 1, "W1C", True, 0), ("FULL", 1, 1, "W1C", True, 0),
                      ("OVERSIZE", 2, 1, "W1C", True, 0)]),
    ("INT_EN", 0x0C, [("NOROUTE", 0, 1, "RW", False, 0), ("FULL", 1, 1, "RW", False, 0),
                      ("OVERSIZE", 2, 1, "RW", False, 0)]),
    ("DROP_CNT", 0x10, [("NOROUTE_CNT", 0, 8, "WC", True, 0), ("FULL_CNT", 8, 8, "WC", True, 0)]),
    ("LEVEL", 0x14, [("LEVEL0", 0, 5, "RO", True, 0), ("LEVEL1", 8, 5, "RO", True, 0)]),
] + [(f"ROUTE{n}", 0x20 + 4 * n, [("EN", 0, 1, "RW", False, 0), ("PORT", 1, 1, "RW", False, 0)])
     for n in range(4)]


class RouterReg(uvm_reg):
    def __init__(self, name, fields):
        super().__init__(name, 32)
        self._spec = fields

    def build(self):
        for fname, lsb, size, access, volatile, reset in self._spec:
            f = uvm_reg_field(fname)
            # has_reset, is_rand, individually_accessible: SystemVerilog
            # UVM's last three arguments, which pyuvm 5 asks for too.
            f.configure(self, size, lsb, access, volatile, reset, True, False, False)
            setattr(self, fname, f)


def field_mask(f):
    return ((1 << f.get_n_bits()) - 1) << f.get_lsb_pos()


def volatile_mask(reg):
    """The bits of the register's volatile fields, which hardware changes on
    its own, so a read can't be compared with the mirror there."""
    m = 0
    for f in reg.get_fields():
        if f.is_volatile():
            m |= field_mask(f)
    return m


def mirrored(reg):
    """The mirror of the register's fields that aren't volatile, 0 in every
    other bit. reg.get_mirrored_value() would log a warning for each
    volatile field."""
    return sum(f.get_mirrored_value() << f.get_lsb_pos()
               for f in reg.get_fields() if not f.is_volatile())


def reset_value(reg):
    return sum(f.get_reset() << f.get_lsb_pos() for f in reg.get_fields())


def reset_mirror(regs):
    """Every field's mirror back to its reset value, leaving alone the lock
    of an operation still under way, which regs.reset() would release."""
    for reg in regs.regs:
        for f in reg.get_fields():
            f.reset("HARD")


class RouterRegs(uvm_reg_block):
    """The router's ten registers, in one map at address 0. `regs` lists them
    in address order; each is also an attribute (`regs.CTRL`)."""

    def __init__(self, name="router_regs"):
        super().__init__(name)
        self.map = self.create_map("map", 0, 4, uvm_endianness_e.UVM_LITTLE_ENDIAN)
        self.regs = []
        for name_, addr, fields in REGISTERS:
            reg = RouterReg(name_, fields)
            reg.configure(self)
            reg.build()
            self.map.add_reg(reg, addr, "RW")
            setattr(self, name_, reg)
            self.regs.append(reg)
        self.lock_model()

    def by_addr(self, addr):
        """The register at byte address `addr`, or None for a bad address."""
        if addr & 3:
            return None
        return self.map.get_reg_by_offset(addr)


class ApbRegAdapter(uvm_reg_adapter):
    """A register operation becomes one ApbItem, with 0 to 2 idle cycles
    before it, as DD105-A's adapter does. PSLVERR comes back as UVM_NOT_OK."""

    def reg2bus(self, rw):
        write = rw.kind == uvm_access_e.UVM_WRITE
        return ApbItem("ral", rw.addr, rw.data if write else 0, write, idle=random.randint(0, 2))

    def bus2reg(self, item, rw):
        rw.kind = uvm_access_e.UVM_WRITE if item.write else uvm_access_e.UVM_READ
        rw.data = item.data
        rw.status = uvm_status_e.UVM_NOT_OK if item.slverr else uvm_status_e.UVM_IS_OK


class RouterRegPredictor(uvm_component):
    """The course's predictor, in place of SystemVerilog UVM's
    uvm_reg_predictor, which pyuvm 5.0.0 has only as a class whose
    constructor raises. It subscribes to the APB monitor, so the mirror
    follows every transfer on the bus, whoever started it: the register
    model's own, the raw ones, and a transfer a reset abandoned and the
    driver started again.

      a write   predict(value, UVM_PREDICT_WRITE): each field takes the value
                its access policy says (RW the value, W1C clears the ones,
                WC clears, RO keeps what it had)
      a read    first, with check_on_read, compare the value read with the
                mirror outside the volatile fields (reserved bits included,
                which must read 0); then predict(value, UVM_PREDICT_READ),
                which takes the value read under all four of the router's
                policies
      a reset   reset_mirror(): every field back to its reset value

    A transfer that ended with PSLVERR, or to an address that isn't a
    register, has no register to predict, and is skipped; the scoreboard
    checks PSLVERR. The env sets `regs` in its connect_phase."""

    def build_phase(self):
        self.bus_in = Fwd("bus_in", self, self.write_bus)
        self.reset_in = Fwd("reset_in", self, self.write_sample)
        self.regs = None
        self.check_on_read = True
        self.reads = self.writes = self.mismatches = 0
        self._in_reset = False

    def write_bus(self, t):
        if t.slverr:
            return
        reg = self.regs.by_addr(t.addr)
        if reg is None:
            return
        if t.write:
            self.writes += 1
            reg.predict(t.data, kind=uvm_predict_e.UVM_PREDICT_WRITE)
            return
        self.reads += 1
        if self.check_on_read:
            dc = volatile_mask(reg)
            want, got = mirrored(reg) | dc, t.data | dc
            if got != want:
                self.mismatches += 1
                self.logger.error(f"cycle {t.cycle}: {reg.get_name()} read {t.data:#x}; the mirror holds "
                                  f"{mirrored(reg):#x}"
                                  + (f" (bits {dc:#x} are volatile and not compared)" if dc else ""))
        reg.predict(t.data, kind=uvm_predict_e.UVM_PREDICT_READ)

    def write_sample(self, s):
        """From the cycle monitor: put the mirror back to the reset values in
        the first cycle of each reset."""
        if not s.rst_n and not self._in_reset:
            reset_mirror(self.regs)
        self._in_reset = not s.rst_n

    def report_phase(self):
        self.logger.info(f"[RAL] {self.reads} register reads checked against the mirror, "
                         f"{self.writes} writes predicted; {self.mismatches} mismatches")


class RegSeq(uvm_sequence):
    """What the two register sequences share. They run on no sequencer: the
    map sends each operation to the APB sequencer itself. A pyuvm sequence has
    a logger of its own, but BaseTest doesn't count it, so these report through
    a component's: the predictor's, unless another is given."""

    def __init__(self, name, regs, logger=None):
        super().__init__(name)
        self.regs = regs
        self.logger = logger or logging.getLogger(name)
        self.errors = 0

    def fail(self, msg):
        self.errors += 1
        self.logger.error(f"[{self.get_name()}] {msg}")

    async def rd(self, reg):
        status, value = await reg.read(uvm_door_e.UVM_FRONTDOOR, self.regs.map)
        if status != uvm_status_e.UVM_IS_OK:
            self.fail(f"reading {reg.get_name()} returned {status.name}")
        return value

    async def wr(self, reg, value):
        status = await reg.write(value, uvm_door_e.UVM_FRONTDOOR, self.regs.map)
        if status != uvm_status_e.UVM_IS_OK:
            self.fail(f"writing {value:#x} to {reg.get_name()} returned {status.name}")


class RegResetSeq(RegSeq):
    """pyuvm's counterpart of uvm_reg_hw_reset_seq. Start it straight after a
    reset, before anything else touches the router: it puts the mirror back
    to the reset values and reads every register, and each must read its
    reset value. Unlike UVM's, it compares the volatile fields too (STATUS,
    DROP_CNT and LEVEL), which holds only while nothing has happened since
    the reset."""

    async def body(self):
        reset_mirror(self.regs)
        for reg in self.regs.regs:
            got, want = await self.rd(reg), reset_value(reg)
            if got != want:
                self.fail(f"{reg.get_name()} reads {got:#x} after reset; its reset value is {want:#x}")


class RegBitBashSeq(RegSeq):
    """pyuvm's counterpart of uvm_reg_bit_bash_seq. For every register, and
    every bit of it that isn't in a volatile field: write the register with
    that bit flipped from what the mirror holds, read it back, and compare
    with the mirror, which the predictor has moved by the field's policy.
    Each bit is flipped twice, so it is written both ways. A read-write bit
    must follow the write; a read-only bit, and every bit outside a field,
    must not change. Run it with no traffic: CTRL.EN and the routes change as
    it goes, and DROP_CNT is cleared by every write to it."""

    async def body(self):
        for reg in self.regs.regs:
            dc = volatile_mask(reg)
            for k in range(reg.get_n_bits()):
                if dc >> k & 1:
                    continue
                for _ in range(2):
                    before = mirrored(reg)
                    await self.wr(reg, before ^ (1 << k))
                    want = mirrored(reg) | dc
                    got = (await self.rd(reg)) | dc
                    if got != want:
                        self.fail(f"writing a {(before >> k & 1) ^ 1} to bit {k} of {reg.get_name()} "
                                  f"(was {before:#x}) read back {got & ~dc:#x}, not {want & ~dc:#x}")
