"""
DD105-B guide example, "Register models in pyuvm": a bus agent for
regblk.sv, a register model of its four registers on pyuvm's classes, an
adapter, a predictor, and three tests.

  BusItem, BusDriver, BusMonitor, BusAgent, BusRawSeq
                  the bus: one transfer per item; BusRawSeq sends one
                  transfer that goes around the register model
  IdReg ... CountReg, RegBlk
                  the register model: four registers in one map
  BusAdapter      a register operation to one BusItem, and back
  RegPredictor    keeps the mirror in step with every transfer the monitor
                  sees (pyuvm's uvm_reg_predictor can't be made)
  RegMirrorTest   a write through the model, a raw write around it, and a
                  read checked against the mirror; then a volatile field.
                  +PREDICT=predictor (the default), none or auto
  RegPredictTest  what each kind of predict() does to four mirrors
  RegQuirksTest   what pyuvm 5.0.0 does with a misspelt access policy, a
                  block that isn't locked, a write to a register the map
                  gives "RO" rights, two operations on one register at
                  once, a reset in the middle of one, mirror() with
                  UVM_CHECK and a back-door read, and which SystemVerilog
                  UVM sequences it doesn't have

The bus driver changes the pins right after a rising edge, and the monitor
reads them at the falling edge, the course's timing rule.
"""

import cocotb
import pyuvm
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge
from cocotb.utils import get_sim_time
import logging

from pyuvm import (ConfigDB, uvm_access_e, uvm_agent, uvm_analysis_port, uvm_check_e,
                   uvm_component, uvm_door_e, uvm_driver, uvm_endianness_e, uvm_monitor,
                   uvm_predict_e, uvm_reg, uvm_reg_adapter, uvm_reg_block, uvm_reg_field,
                   uvm_sequence, uvm_sequence_item, uvm_sequencer, uvm_status_e,
                   uvm_subscriber)

from dd105b_base import REG_MODEL_LOGGER, BaseTest


# ── the bus ──────────────────────────────────────────────────────────────────

class BusItem(uvm_sequence_item):
    def __init__(self, name="bus_item", write=False, addr=0, wdata=0):
        super().__init__(name)
        self.write, self.addr, self.wdata, self.rdata = write, addr, wdata, 0

    def __str__(self):
        return (f"write {self.wdata:04x} to {self.addr:x}" if self.write
                else f"read {self.rdata:04x} from {self.addr:x}")


class BusDriver(uvm_driver):
    """One transfer per item: sel for one cycle, then an idle cycle."""

    def build_phase(self):
        self.dut = ConfigDB().get(self, "", "DUT")

    async def run_phase(self):
        d = self.dut
        while True:
            t = await self.seq_item_port.get_next_item()
            await RisingEdge(d.clk)
            d.sel.value, d.wr.value = 1, int(t.write)
            d.addr.value, d.wdata.value = t.addr, t.wdata
            await FallingEdge(d.clk)
            t.rdata = int(d.rdata.value)
            await RisingEdge(d.clk)
            d.sel.value = 0
            self.seq_item_port.item_done()


class BusMonitor(uvm_monitor):
    """A BusItem for every transfer, written at the falling edge of its cycle."""

    def build_phase(self):
        self.ap = uvm_analysis_port("ap", self)
        self.dut = ConfigDB().get(self, "", "DUT")

    async def run_phase(self):
        d = self.dut
        while True:
            await FallingEdge(d.clk)
            if d.rst_n.value and d.sel.value:
                t = BusItem("seen", bool(d.wr.value), int(d.addr.value), int(d.wdata.value))
                t.rdata = int(d.rdata.value)
                self.ap.write(t)


class BusAgent(uvm_agent):
    def build_phase(self):
        self.sqr = uvm_sequencer("sqr", self)
        self.drv = BusDriver.create("drv", self)
        self.mon = BusMonitor.create("mon", self)

    def connect_phase(self):
        self.drv.seq_item_port.connect(self.sqr.seq_item_export)


class BusRawSeq(uvm_sequence):
    """One transfer, straight to the bus agent's sequencer."""

    def __init__(self, name="raw", write=False, addr=0, wdata=0):
        super().__init__(name)
        self.write, self.addr, self.wdata = write, addr, wdata

    async def body(self):
        t = BusItem("raw", self.write, self.addr, self.wdata)
        await self.start_item(t)
        await self.finish_item(t)


# ── the register model ───────────────────────────────────────────────────────
# field.configure(parent, size, lsb_pos, access, volatile, reset,
#                 has_reset, is_rand, individually_accessible)

class IdReg(uvm_reg):
    def __init__(self, name="ID"):
        super().__init__(name, 16)

    def build(self):
        self.ID = uvm_reg_field("ID")
        self.ID.configure(self, 16, 0, "RO", False, 0x105B, True, False, False)


class CtrlReg(uvm_reg):
    def __init__(self, name="CTRL"):
        super().__init__(name, 16)

    def build(self):
        self.EN = uvm_reg_field("EN")
        self.EN.configure(self, 1, 0, "RW", False, 0, True, False, False)
        self.MODE = uvm_reg_field("MODE")
        self.MODE.configure(self, 3, 1, "RW", False, 0, True, False, False)


class FlagsReg(uvm_reg):
    def __init__(self, name="FLAGS"):
        super().__init__(name, 16)

    def build(self):
        self.OVF = uvm_reg_field("OVF")
        self.OVF.configure(self, 1, 0, "W1C", True, 0, True, False, False)
        self.ERR = uvm_reg_field("ERR")
        self.ERR.configure(self, 1, 1, "W1C", True, 0, True, False, False)


class CountReg(uvm_reg):
    def __init__(self, name="COUNT"):
        super().__init__(name, 16)

    def build(self):
        self.COUNT = uvm_reg_field("COUNT")
        self.COUNT.configure(self, 8, 0, "WC", True, 0, True, False, False)


class RegBlk(uvm_reg_block):
    """The four registers in one map, at byte addresses 0x0 to 0xC on a
    16-bit (2-byte) bus. The block is locked once they're all in."""

    def __init__(self, name="regs"):
        super().__init__(name)
        self.map = self.create_map("map", 0x0, 2, uvm_endianness_e.UVM_LITTLE_ENDIAN)
        self.ID = self.add(IdReg("ID"), 0x0, "RO")
        self.CTRL = self.add(CtrlReg("CTRL"), 0x4)
        self.FLAGS = self.add(FlagsReg("FLAGS"), 0x8)
        self.COUNT = self.add(CountReg("COUNT"), 0xC)
        self.lock_model()

    def add(self, reg, addr, rights="RW"):
        reg.configure(self)
        reg.build()
        self.map.add_reg(reg, addr, rights)
        return reg

    def by_addr(self, addr):
        return self.map.get_reg_by_offset(addr)


def mirror_of(reg):
    """The register's mirror, put together from its fields' mirrors without
    the warning get_mirrored_value() logs for each volatile field."""
    return sum(f._mirrored << f.get_lsb_pos() for f in reg.get_fields())


class BusAdapter(uvm_reg_adapter):
    def reg2bus(self, rw):
        """rw.addr is the register's address, an int."""
        write = rw.kind == uvm_access_e.UVM_WRITE
        return BusItem("reg", write, rw.addr, rw.data if write else 0)

    def bus2reg(self, t, rw):
        rw.kind = uvm_access_e.UVM_WRITE if t.write else uvm_access_e.UVM_READ
        rw.data = t.wdata if t.write else t.rdata
        rw.status = uvm_status_e.UVM_IS_OK


class RegPredictor(uvm_subscriber):
    """A write: predict(value, UVM_PREDICT_WRITE), so each field follows its
    access policy. A read: predict(value, UVM_PREDICT_READ), so each field
    takes the value read."""

    def build_phase(self):
        self.regs = None

    def write(self, t):
        reg = self.regs.by_addr(t.addr)
        if reg is None:
            return
        if t.write:
            reg.predict(t.wdata, kind=uvm_predict_e.UVM_PREDICT_WRITE)
        else:
            reg.predict(t.rdata, kind=uvm_predict_e.UVM_PREDICT_READ)


class RegEnv(uvm_component):
    def build_phase(self):
        self.dut = ConfigDB().get(self, "", "DUT")
        self.bus = BusAgent.create("bus", self)
        self.predictor = RegPredictor.create("predictor", self)
        self.regs = RegBlk("regs")
        self.adapter = BusAdapter("adapter")

    def connect_phase(self):
        self.regs.map.set_sequencer(self.bus.sqr, self.adapter)
        self.regs.reset("HARD")
        self.predictor.regs = self.regs
        self.mode = cocotb.plusargs.get("PREDICT", "predictor")
        if self.mode == "predictor":
            self.bus.mon.ap.connect(self.predictor.analysis_export)
        elif self.mode == "auto":
            self.regs.map.set_auto_predict(True)


# ── the tests ────────────────────────────────────────────────────────────────

class RegBaseTest(BaseTest):
    def build_phase(self):
        ConfigDB().set(None, "*", "DUT", cocotb.top)
        self.env = RegEnv.create("env", self)

    async def start(self):
        d = cocotb.top
        for s in ("rst_n", "sel", "wr", "addr", "wdata", "ev_ovf", "ev_err"):
            getattr(d, s).value = 0
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        for _ in range(2):
            await RisingEdge(d.clk)
        d.rst_n.value = 1
        self.regs = self.env.regs
        self.map = self.regs.map

    def say(self, msg):
        self.logger.info(f"[RAL] {msg}")

    async def write(self, reg, value):
        return await reg.write(value, uvm_door_e.UVM_FRONTDOOR, self.map)

    async def read(self, reg):
        return await reg.read(uvm_door_e.UVM_FRONTDOOR, self.map)

    async def raw_write(self, addr, value):
        await BusRawSeq("raw", True, addr, value).start(self.env.bus.sqr)


@pyuvm.test()
class RegMirrorTest(RegBaseTest):
    async def run_phase(self):
        self.raise_objection()
        await self.start()
        regs, d = self.regs, cocotb.top
        self.say(f"predict: {self.env.mode}")

        status = await self.write(regs.CTRL, 0x0005)
        self.say(f"write(0x0005) to CTRL through the model returned {status.name}; "
                 f"the mirror holds {regs.CTRL.get_mirrored_value():04x}")
        await self.raw_write(0x4, 0x000B)
        self.say(f"a raw write of 000b to CTRL, around the model; "
                 f"the mirror holds {regs.CTRL.get_mirrored_value():04x}")
        before = regs.CTRL.get_mirrored_value()
        status, value = await self.read(regs.CTRL)
        self.say(f"read CTRL through the model: {value:04x}; the mirror held {before:04x} "
                 f"before the read: {'match' if value == before else 'MISMATCH'}")

        # A volatile field: the design sets FLAGS.OVF on its own.
        await RisingEdge(d.clk)
        d.ev_ovf.value = 1
        await RisingEdge(d.clk)
        d.ev_ovf.value = 0
        self.say(f"after an overflow event, the mirror of FLAGS holds {mirror_of(regs.FLAGS):04x}")
        status, value = await self.read(regs.FLAGS)
        self.say(f"read FLAGS through the model: {value:04x}; the mirror now holds "
                 f"{mirror_of(regs.FLAGS):04x}")
        self.drop_objection()


@pyuvm.test()
class RegPredictTest(RegBaseTest):
    """predict() on its own, no transfers: what each kind does to a mirror."""

    async def run_phase(self):
        self.raise_objection()
        await self.start()
        regs = self.regs
        W, R, D = (uvm_predict_e.UVM_PREDICT_WRITE, uvm_predict_e.UVM_PREDICT_READ,
                   uvm_predict_e.UVM_PREDICT_DIRECT)
        steps = [(regs.FLAGS, [(0x3, D), (0x1, W), (0x2, R), (0x0, D)]),
                 (regs.COUNT, [(0x2A, D), (0x5, W), (0x2A, R)]),
                 (regs.CTRL, [(0xB, W), (0x5, R)]),
                 (regs.ID, [(0x1234, W)])]
        for reg, calls in steps:
            access = reg.get_fields()[0].get_access()
            self.say(f"{reg.get_name()} ({access}), after the reset: {mirror_of(reg):#x}")
            for value, kind in calls:
                reg.predict(value, kind=kind)
                self.say(f"  then predict({value:#x}, {kind.name})".ljust(44)
                         + f"{mirror_of(reg):#x}")
        self.drop_objection()


class SayRegModel(logging.Handler):
    """Prints what pyuvm's register layer logs, as a [RAL] line."""

    def __init__(self, test):
        super().__init__()
        self.test = test

    def emit(self, record):
        self.test.say(f"  RegModel {record.levelname}: {record.getMessage()}")


class TypoReg(uvm_reg):
    def __init__(self, name="TYPO"):
        super().__init__(name, 16)

    def build(self):
        self.F = uvm_reg_field("F")
        self.F.configure(self, 1, 0, "W1c", False, 0, True, False, False)


class UnlockedBlk(uvm_reg_block):
    """RegBlk's CTRL alone, in a block that is never locked."""

    def __init__(self, name="unlocked"):
        super().__init__(name)
        self.map = self.create_map("map", 0x0, 2, uvm_endianness_e.UVM_LITTLE_ENDIAN)
        self.R = CtrlReg("R")
        self.R.configure(self)
        self.R.build()
        self.map.add_reg(self.R, 0x4, "RW")


@pyuvm.test()
class RegQuirksTest(RegBaseTest):
    """The errors pyuvm logs here are made on purpose, so this test prints
    them instead of letting BaseTest count them."""

    def _count_errors(self):
        super()._count_errors()
        rm = logging.getLogger(REG_MODEL_LOGGER)
        rm.removeHandler(self.errors)
        if not any(isinstance(h, SayRegModel) for h in rm.handlers):
            rm.addHandler(SayRegModel(self))
        rm.propagate = False

    async def run_phase(self):
        self.raise_objection()
        await self.start()
        regs, d = self.regs, cocotb.top

        # An access policy pyuvm doesn't know: an error, and "NOACCESS".
        t = TypoReg("TYPO")
        t.configure(uvm_reg_block("scratch"))
        t.build()
        self.say(f'a field configured with "W1c" has the policy {t.F._access}')

        # A map finds a register by its address only in a locked block.
        u = UnlockedBlk()
        self.say(f"get_reg_by_offset(0x4) in a block that isn't locked: "
                 f"{u.map.get_reg_by_offset(0x4)}")

        # ID is added to the map with "RO" rights.
        status = await self.write(regs.ID, 0x1234)
        self.say(f"write(0x1234) to ID, which the map gives RO rights: {status.name}")

        # Two operations on one register at once.
        async def write(value):
            status = await self.write(regs.CTRL, value)
            return f"{status.name} at {get_sim_time('ns'):.0f} ns"
        t1 = cocotb.start_soon(write(0x1))
        t2 = cocotb.start_soon(write(0x2))
        r1, r2 = await t1, await t2
        self.say(f"two writes to CTRL at once: the first {r1}; the second {r2}")

        # predict(DIRECT) while the register's own operation is under way.
        t3 = cocotb.start_soon(self.write(regs.CTRL, 0x3))
        await RisingEdge(d.clk)
        ok = regs.CTRL.predict(0x0, kind=uvm_predict_e.UVM_PREDICT_DIRECT)
        await t3
        self.say(f"predict(0x0, DIRECT) on CTRL during a write returned {ok}")

        # A reset in the middle of an operation.
        t4 = cocotb.start_soon(self.write(regs.CTRL, 0x4))
        await RisingEdge(d.clk)
        regs.reset("HARD")
        try:
            await t4
            self.say("regs.reset() during a write to CTRL: the write went through")
        except Exception as e:
            msg = str(e).split(" <")[0]  # without the lock's id, which changes
            self.say(f"regs.reset() during a write to CTRL: the write raised "
                     f"{type(e).__name__}: {msg}")

        # mirror() with UVM_CHECK against a mirror that is out of date: CTRL
        # holds 0007, and the mirror is set to 0003 by hand.
        await self.raw_write(0x4, 0x0007)
        regs.CTRL.predict(0x0003, kind=uvm_predict_e.UVM_PREDICT_DIRECT)
        status = await regs.CTRL.mirror(uvm_check_e.UVM_CHECK, uvm_door_e.UVM_FRONTDOOR,
                                        self.map)
        self.say(f"mirror(UVM_CHECK) of CTRL returned {status.name}; the mirror now holds "
                 f"{regs.CTRL.get_mirrored_value():04x}")

        # The mirror of a volatile field.
        self.say(f"FLAGS.get_mirrored_value(): {regs.FLAGS.get_mirrored_value():04x}")

        # The back door.
        try:
            await regs.ID.read(uvm_door_e.UVM_BACKDOOR, self.map)
            self.say("a back-door read of ID went through")
        except Exception as e:
            self.say(f"a back-door read of ID: {type(e).__name__}")

        # What SystemVerilog UVM has and pyuvm 5.0.0 doesn't.
        seqs = [s for s in ("uvm_reg_hw_reset_seq", "uvm_reg_bit_bash_seq", "uvm_reg_access_seq")
                if not hasattr(pyuvm, s)]
        self.say(f"pyuvm has no {', '.join(seqs)}")
        try:
            pyuvm.uvm_reg_predictor("p", self)
            self.say("made a uvm_reg_predictor")
        except Exception as e:
            self.say(f"uvm_reg_predictor(\"p\", self) raised {type(e).__name__}")
        self.drop_objection()
