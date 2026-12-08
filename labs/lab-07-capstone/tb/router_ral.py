"""
DD105-B Lab 07: the router's register layer, on pyuvm 5.0.0. Lab 06's
solution, unchanged apart from these comments.

  IdReg ... RouteReg  the router's registers, one class each (the four
                      ROUTE registers share RouteReg), with the fields of
                      router-spec.md's "Register map"
  RouterRegs          the register model: the ten registers in one map
  ApbRegAdapter       a register operation to one ApbItem, and back (Lab 06)
  RouterRegPredictor  keeps the model's mirror in step with every transfer
                      the APB monitor sees, and checks every read (Lab 06)
  RegSeq              what the two register sequences share
  RegResetSeq         reads every register it can check and compares it
                      with its reset value (Lab 06)
  RegBitBashSeq       writes every bit outside a volatile field both ways
                      and reads it back (Lab 06)

pyuvm 5.0.0 has the classes for the model, the map and the adapter, and
auto-predict, but nothing that updates the mirror from what a bus monitor
sees: its uvm_reg_predictor can't be made (its constructor raises).
None of SystemVerilog UVM's built-in register sequences is there either. So
this lab writes the predictor and the two sequences.

This file imports nothing from the course venv, so `make regcheck`, and the
graders before every verdict, can build RouterRegs with the image's own
Python.

The fields of STATUS, DROP_CNT, LEVEL and the ROUTE registers, the adapter,
the predictor's write() and both sequences' body() are filled in, as Lab
06's Parts 2 and 3 asked. Nothing in this file is left for you to write.
"""

from pyuvm import (uvm_access_e, uvm_door_e, uvm_endianness_e, uvm_predict_e, uvm_reg,
                   uvm_reg_adapter, uvm_reg_block, uvm_reg_field, uvm_sequence, uvm_status_e,
                   uvm_subscriber)

# The ten addresses of the register map (router-spec.md). Every other one of
# the 256 is a bad address, which gets PSLVERR.
ADDRS = (0x00, 0x04, 0x08, 0x0C, 0x10, 0x14, 0x20, 0x24, 0x28, 0x2C)


def good_addr(a):
    """True for the ten addresses that have a register."""
    return a in ADDRS


# ── the registers ────────────────────────────────────────────────────────────
# Each register's build() makes its fields and configures each one:
#
#   field.configure(parent, size, lsb_pos, access, volatile, reset,
#                   has_reset, is_rand, individually_accessible)
#
# with the field's width and lowest bit, its access policy ("RO", "RW",
# "W1C", "WC", ...), whether the router changes it on its own (volatile), and
# its reset value. The last three are SystemVerilog UVM's, and pyuvm 5 warns
# if you leave them out: every field here has a reset value, none is
# randomized, and none can be accessed on its own (True, False, False).
# RouterRegs calls each register's build() after its configure(), as a
# SystemVerilog UVM register block does.

class IdReg(uvm_reg):
    """ID (0x00): the design's ID, read-only."""

    def __init__(self, name="ID"):
        super().__init__(name, 32)

    def build(self):
        self.ID = uvm_reg_field("ID")
        self.ID.configure(self, 32, 0, "RO", False, 0xD105_0001, True, False, False)


class CtrlReg(uvm_reg):
    """CTRL (0x04): EN, which opens the input."""

    def __init__(self, name="CTRL"):
        super().__init__(name, 32)

    def build(self):
        self.EN = uvm_reg_field("EN")
        self.EN.configure(self, 1, 0, "RW", False, 0, True, False, False)


class StatusReg(uvm_reg):
    """STATUS (0x08): NOROUTE, FULL and OVERSIZE, which the router sets and a
    write of 1 clears."""

    def __init__(self, name="STATUS"):
        super().__init__(name, 32)

    def build(self):
        self.NOROUTE = uvm_reg_field("NOROUTE")
        self.NOROUTE.configure(self, 1, 0, "W1C", True, 0, True, False, False)
        self.FULL = uvm_reg_field("FULL")
        self.FULL.configure(self, 1, 1, "W1C", True, 0, True, False, False)
        self.OVERSIZE = uvm_reg_field("OVERSIZE")
        self.OVERSIZE.configure(self, 1, 2, "W1C", True, 0, True, False, False)


class IntEnReg(uvm_reg):
    """INT_EN (0x0C): one interrupt enable per STATUS bit."""

    def __init__(self, name="INT_EN"):
        super().__init__(name, 32)

    def build(self):
        self.NOROUTE = uvm_reg_field("NOROUTE")
        self.NOROUTE.configure(self, 1, 0, "RW", False, 0, True, False, False)
        self.FULL = uvm_reg_field("FULL")
        self.FULL.configure(self, 1, 1, "RW", False, 0, True, False, False)
        self.OVERSIZE = uvm_reg_field("OVERSIZE")
        self.OVERSIZE.configure(self, 1, 2, "RW", False, 0, True, False, False)


class DropCntReg(uvm_reg):
    """DROP_CNT (0x10): the two drop counters, which the router counts and any
    write clears."""

    def __init__(self, name="DROP_CNT"):
        super().__init__(name, 32)

    def build(self):
        self.NOROUTE_CNT = uvm_reg_field("NOROUTE_CNT")
        self.NOROUTE_CNT.configure(self, 8, 0, "WC", True, 0, True, False, False)
        self.FULL_CNT = uvm_reg_field("FULL_CNT")
        self.FULL_CNT.configure(self, 8, 8, "WC", True, 0, True, False, False)


class LevelReg(uvm_reg):
    """LEVEL (0x14): how many beats each output's buffer holds, read-only."""

    def __init__(self, name="LEVEL"):
        super().__init__(name, 32)

    def build(self):
        self.LEVEL0 = uvm_reg_field("LEVEL0")
        self.LEVEL0.configure(self, 5, 0, "RO", True, 0, True, False, False)
        self.LEVEL1 = uvm_reg_field("LEVEL1")
        self.LEVEL1.configure(self, 5, 8, "RO", True, 0, True, False, False)


class RouteReg(uvm_reg):
    """ROUTE0 to ROUTE3 (0x20 to 0x2C): one routing table entry each."""

    def __init__(self, name="ROUTE"):
        super().__init__(name, 32)

    def build(self):
        self.EN = uvm_reg_field("EN")
        self.EN.configure(self, 1, 0, "RW", False, 0, True, False, False)
        self.PORT = uvm_reg_field("PORT")
        self.PORT.configure(self, 1, 1, "RW", False, 0, True, False, False)


class RouterRegs(uvm_reg_block):
    """The router's ten registers in one map, `map`. Each register is an
    attribute (regs.CTRL, regs.STATUS, ...; the routing table is
    regs.ROUTE[0] to regs.ROUTE[3]), and `regs` lists all ten in address
    order.

    The map finds a register by its address (get_reg_by_offset()) only
    once the block is locked, so the constructor ends with lock_model().
    Every register is added with the rights "RW": pyuvm refuses a write
    through the model to a register added "RO", and the router takes a
    write to ID or LEVEL and ignores it, which the bit bash checks. Each
    field's access policy says what a write does to it."""

    def __init__(self, name="regs"):
        super().__init__(name)
        self.map = self.create_map("map", 0, 4, uvm_endianness_e.UVM_LITTLE_ENDIAN)
        self.ID = self.add(IdReg("ID"), 0x00)
        self.CTRL = self.add(CtrlReg("CTRL"), 0x04)
        self.STATUS = self.add(StatusReg("STATUS"), 0x08)
        self.INT_EN = self.add(IntEnReg("INT_EN"), 0x0C)
        self.DROP_CNT = self.add(DropCntReg("DROP_CNT"), 0x10)
        self.LEVEL = self.add(LevelReg("LEVEL"), 0x14)
        self.ROUTE = [self.add(RouteReg(f"ROUTE{n}"), 0x20 + 4 * n) for n in range(4)]
        self.regs = [self.ID, self.CTRL, self.STATUS, self.INT_EN, self.DROP_CNT, self.LEVEL,
                     *self.ROUTE]
        self.lock_model()

    def add(self, reg, addr):
        reg.configure(self)
        reg.build()
        self.map.add_reg(reg, addr, "RW")
        return reg

    def by_addr(self, addr):
        """The register at byte address `addr`, or None for a bad address."""
        if not good_addr(addr):
            return None
        return self.map.get_reg_by_offset(addr)


def field_mask(f):
    """The bits of field f in its register."""
    return ((1 << f.get_n_bits()) - 1) << f.get_lsb_pos()


def volatile_mask(reg):
    """The bits of reg's volatile fields, which the router changes on its
    own, so a read can't be compared with the mirror there."""
    m = 0
    for f in reg.get_fields():
        if f.is_volatile():
            m |= field_mask(f)
    return m


def reset_value(reg):
    """The value reg holds after a reset: each field's reset value in its place."""
    return sum(f.get_reset() << f.get_lsb_pos() for f in reg.get_fields())


def mirrored(reg):
    """The mirror of reg outside its volatile fields, with 0 in their bits.
    Use it instead of reg.get_mirrored_value(), which logs a warning on the
    RegModel logger for every volatile field each time you call it; a
    check here never compares those bits anyway."""
    return sum(f.get_mirrored_value() << f.get_lsb_pos()
               for f in reg.get_fields() if not f.is_volatile())


def reset_mirror(regs):
    """Put every field's mirror back at its reset value. regs.reset() does
    that too, but it also releases the lock that a register's read() or
    write() holds while it runs, and an operation still under way then
    raises RuntimeError when it ends. This one leaves the locks alone, so
    it is safe in the middle of a reset."""
    for reg in regs.regs:
        for f in reg.get_fields():
            f.reset("HARD")


# ── the adapter ──────────────────────────────────────────────────────────────

class ApbRegAdapter(uvm_reg_adapter):
    """The map calls reg2bus() with each register operation, starts the
    ApbItem it returns on the APB sequencer, and when the driver has
    finished the transfer calls bus2reg() with the same item. The value
    bus2reg() puts in rw.status is what the register's read() or write()
    returns."""

    def reg2bus(self, rw):
        """One ApbItem for the operation rw: rw.kind is
        uvm_access_e.UVM_WRITE or UVM_READ, rw.addr is the register's byte
        address, a number, and rw.data is the value to write."""
        # Imported here, not at the top: router_agents imports pyvsc, and
        # `make regcheck` builds this file's model with the image's own
        # Python, which has no pyvsc.
        from router_agents import ApbItem
        t = ApbItem.create("reg")
        t.write = rw.kind == uvm_access_e.UVM_WRITE
        t.addr = rw.addr
        t.wdata = rw.data if t.write else 0
        return t

    def bus2reg(self, t, rw):
        """The finished transfer t, back into rw: the data written or read,
        and the status, UVM_NOT_OK when the transfer ended with PSLVERR."""
        rw.kind = uvm_access_e.UVM_WRITE if t.write else uvm_access_e.UVM_READ
        rw.data = t.wdata if t.write else t.rdata
        rw.status = uvm_status_e.UVM_NOT_OK if t.slverr else uvm_status_e.UVM_IS_OK


# ── the predictor ────────────────────────────────────────────────────────────

class RouterRegPredictor(uvm_subscriber):
    """The course's stand-in for SystemVerilog UVM's uvm_reg_predictor
    (pyuvm's class of that name can't be made: its constructor raises). It subscribes
    to the APB monitor, so the mirror follows every transfer on the bus,
    whoever started it: the register model's own operations, and the raw
    transfers of Lab 04's steps and Lab 05's sequence alike.

      a write   predict(value, UVM_PREDICT_WRITE): each field takes the
                value its access policy gives (RW the value written, W1C
                clears the bits written as 1, WC clears, RO keeps its value)
      a read    compare the value read with the mirror outside the volatile
                fields (reserved bits included, which must read 0, as the
                mirror has them), then predict(value, UVM_PREDICT_READ)

    A transfer that ended with PSLVERR, or to an address with no register,
    is skipped: there is no register to predict, and the scoreboard checks
    those. The env gives the predictor the model in its connect_phase."""

    def build_phase(self):
        self.regs = None            # the register model; the env sets it
        self.reads = 0              # reads checked against the mirror
        self.writes = 0             # writes predicted
        self.mismatches = 0         # reads that didn't match

    def write(self, t):
        """One transfer the APB monitor saw complete (an ApbItem, with the
        cycle it completed in)."""
        if t.slverr:
            return
        reg = self.regs.by_addr(t.addr)
        if reg is None:
            return
        if t.write:
            self.writes += 1
            reg.predict(t.wdata, kind=uvm_predict_e.UVM_PREDICT_WRITE)
            return
        self.reads += 1
        dc = volatile_mask(reg)
        want = mirrored(reg)
        if (t.rdata | dc) != (want | dc):
            self.mismatches += 1
            self.logger.error(f"[RAL] {reg.get_name()} read {t.rdata:#x} in cycle {t.cycle}; "
                              f"the mirror holds {want:#x}")
        reg.predict(t.rdata, kind=uvm_predict_e.UVM_PREDICT_READ)

    def report_phase(self):
        self.logger.info(f"[RAL] {self.reads} register reads checked against the mirror, "
                         f"{self.writes} writes predicted; {self.mismatches} mismatches")


# ── the register sequences ───────────────────────────────────────────────────

class RegSeq(uvm_sequence):
    """What the two register sequences share. They run on no sequencer: the
    map sends each operation to the APB sequencer itself. A pyuvm sequence
    has a logger of its own, but BaseTest counts only the errors of
    components (and of pyuvm's RegModel logger), so they report through the
    logger of a component; the virtual sequence passes the env's. When one ends,
    it logs one line with what it read and how many mismatches it found."""

    def __init__(self, name, regs, logger):
        super().__init__(name)
        self.regs = regs
        self.logger = logger
        self.n_reads = 0
        self.n_writes = 0
        self.errors = 0
        self.read_names = []        # the registers read, each once, in order

    def fail(self, msg):
        """Report one mismatch."""
        self.errors += 1
        self.logger.error(f"[{self.get_name()}] {msg}")

    async def rd(self, reg):
        """Read reg through the model; returns the value read."""
        status, value = await reg.read(uvm_door_e.UVM_FRONTDOOR, self.regs.map)
        self.n_reads += 1
        if reg.get_name() not in self.read_names:
            self.read_names.append(reg.get_name())
        if status != uvm_status_e.UVM_IS_OK:
            self.fail(f"reading {reg.get_name()} returned {status.name}")
        return value

    async def wr(self, reg, value):
        """Write value to reg through the model."""
        status = await reg.write(value, uvm_door_e.UVM_FRONTDOOR, self.regs.map)
        self.n_writes += 1
        if status != uvm_status_e.UVM_IS_OK:
            self.fail(f"writing {value:#x} to {reg.get_name()} returned {status.name}")

    async def post_body(self):
        """pyuvm calls this when body() returns."""
        names = ", ".join(self.read_names)
        self.logger.info(f"[{self.get_name()}] {self.n_writes} writes and {self.n_reads} reads "
                         f"of {len(self.read_names)} registers ({names}); "
                         f"{self.errors} mismatches")


class RegResetSeq(RegSeq):
    """pyuvm's stand-in for uvm_reg_hw_reset_seq. Start it while the router
    still holds its reset values, before anything has written a register.
    It puts the mirror at the reset values, then reads every register that
    has a field it can check, one that isn't volatile, and compares the
    value read with the register's reset value outside its volatile fields.
    A register whose fields are all volatile is skipped, as UVM's sequence
    skips it."""

    async def body(self):
        reset_mirror(self.regs)
        for reg in self.regs.regs:
            if all(f.is_volatile() for f in reg.get_fields()):
                continue
            dc = volatile_mask(reg)
            want = reset_value(reg)
            got = await self.rd(reg)
            if (got | dc) != (want | dc):
                self.fail(f"{reg.get_name()} reads {got:#x} after reset; its reset value is {want:#x}")


class RegBitBashSeq(RegSeq):
    """pyuvm's stand-in for uvm_reg_bit_bash_seq. For every register, and
    every bit of it that isn't in a volatile field: write the register with
    that bit flipped from what the mirror holds, take the mirror (which the
    predictor has moved by the field's policy), read the register back, and
    compare the two outside the volatile fields. Each bit is flipped twice,
    so it is written both ways. A read-write bit follows the write; a
    read-only bit, and every reserved bit, keeps its value. Run it with no
    traffic: CTRL.EN and the routes change as it goes, and every write to
    DROP_CNT clears the counters."""

    async def body(self):
        for reg in self.regs.regs:
            dc = volatile_mask(reg)
            for k in range(reg.get_n_bits()):
                if dc >> k & 1:
                    continue
                for _ in range(2):
                    before = mirrored(reg)
                    await self.wr(reg, before ^ (1 << k))
                    # The predictor has already seen the write: the monitor
                    # reports a transfer in the cycle it completes, and
                    # write() returns at the edge after it. Take the mirror
                    # now, because once the read completes the predictor
                    # puts the value read in it.
                    want = mirrored(reg)
                    got = await self.rd(reg)
                    if (got | dc) != (want | dc):
                        self.fail(f"writing a {(before >> k & 1) ^ 1} to bit {k} of {reg.get_name()} "
                                  f"(was {before:#x}) read back {got:#x}, not {want:#x}")
