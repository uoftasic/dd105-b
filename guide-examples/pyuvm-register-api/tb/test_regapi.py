"""
DD105-B guide example for docs/reference/pyuvm-register-api.md: what
pyuvm 5.0.0's register layer does, run on the router in the course image.

  RegPolicyTest       no bus: predict() on a field of every access policy,
                      predict()'s arguments, what configure(), add_reg() and
                      reset() refuse, and which methods and classes exist
  RegOpsTest          read(), write(), mirror() and update() through the map:
                      what each returns, what reaches the adapter, and what
                      happens to the mirror
  RegTwoOpsTest       two operations on one register at once, and on two
  RegBackdoorTest     the back door and the other doors
  RegAutoPredictTest  the map's auto-predict and check-on-read, turned on
  RegAddrTest         register addresses, the map's base address, the lock,
                      and a map that gives a register "RO" rights

The bus side is labs/ref's APB agent, its register model (RouterRegs) and
its adapter (ApbRegAdapter), on the golden router. Every line the tests
print starts with "REGAPI", so `grep REGAPI` pulls them out of run.log.
pyuvm's register layer reports a wrong call on the "RegModel" logger, not
by raising; this file prints each of those records as a REGAPI line too.
Each test catches what an operation raises and prints it, so the test
itself passes.
"""

import logging
import warnings

import cocotb
import pyuvm
from pyuvm import (uvm_check_e, uvm_door_e, uvm_endianness_e, uvm_env, uvm_mem,
                   uvm_predict_e, uvm_reg, uvm_reg_block, uvm_reg_field, uvm_reg_map,
                   uvm_reg_predictor, uvm_subscriber)

from apb_agent import ApbAgent
from dd105b_base import RouterBaseTest
from router_ral import ApbRegAdapter, RouterRegs

DIRECT = uvm_predict_e.UVM_PREDICT_DIRECT
READ = uvm_predict_e.UVM_PREDICT_READ
WRITE = uvm_predict_e.UVM_PREDICT_WRITE
FD = uvm_door_e.UVM_FRONTDOOR
LE = uvm_endianness_e.UVM_LITTLE_ENDIAN

# SystemVerilog UVM's predefined access policies, in the order its manual
# lists them.
POLICIES = ["RO", "RW", "RC", "RS", "WRC", "WRS", "WC", "WS", "WSRC", "WCRS", "W1C", "W1S",
            "W1T", "W0C", "W0S", "W0T", "W1SRC", "W1CRS", "W0SRC", "W0CRS", "WO", "WOC", "WOS",
            "W1", "WO1", "NOACCESS"]


def say(msg):
    print(f"REGAPI {msg}", flush=True)


class SayRegModel(logging.Handler):
    """Prints each record pyuvm's register layer logs, as a REGAPI line."""

    def emit(self, record):
        say(f"  RegModel {record.levelname}: {record.getMessage()}")


def fmt(r):
    """A value an operation returned: a uvm_status_e, a (status, data) pair, or None."""
    if isinstance(r, tuple):
        return f"({r[0].name}, {r[1]:#x})"
    if hasattr(r, "name"):
        return r.name
    return repr(r)


async def attempt(label, coro):
    """Await coro and say what it returned or raised, and any warning."""
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            r = await coro
        except Exception as e:
            say(f"{label}: raised {type(e).__name__}: {e}")
            return None
    say(f"{label}: returned {fmt(r)}")
    for x in w:
        say(f"  {x.category.__name__}: {x.message}")
    return r


def tryit(label, fn):
    """Call fn and say what it returned or raised, and any warning."""
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        try:
            r = fn()
        except Exception as e:
            say(f"{label}: raised {type(e).__name__}: {e}")
            return
    say(f"{label}: {r}")
    for x in w:
        say(f"  {x.category.__name__}: {x.message}")


def mirror_of(reg):
    """The register's mirror, from its fields' mirrors, without the warning
    get_mirrored_value() logs for a volatile field."""
    return sum(f._mirrored << f.get_lsb_pos() for f in reg.get_fields())


class OneFieldReg(uvm_reg):
    """A 32-bit register with one field, F."""

    def __init__(self, name, access="RW", reset=0x5, size=4, lsb=0):
        super().__init__(name, 32)
        self.f_args = (size, lsb, access, reset)

    def build(self):
        size, lsb, access, reset = self.f_args
        self.F = uvm_reg_field("F")
        self.F.configure(self, size, lsb, access, False, reset, True, False, False)


class TwoFieldReg(uvm_reg):
    """STATUS's NOROUTE (bit 0) and FULL (bit 1), configured in the order
    given: a list of (name, lsb, size)."""

    def __init__(self, name, order):
        super().__init__(name, 32)
        self.order = order

    def build(self):
        for n, lsb, size in self.order:
            f = uvm_reg_field(n)
            f.configure(self, size, lsb, "W1C", True, 0, True, False, False)


def built(reg, blk):
    """reg configured in blk and built, as a block's build does."""
    reg.configure(blk)
    reg.build()
    return reg


# ── the bus side ─────────────────────────────────────────────────────────────

class SayAdapter(ApbRegAdapter):
    """labs/ref's adapter, saying what the map hands it."""

    def reg2bus(self, rw):
        say(f"  reg2bus() got a {type(rw).__name__}: kind {rw.kind.name}, addr {rw.addr!r}, "
            f"data {rw.data:#x}, n_bits {rw.n_bits}, byte_en {rw.byte_en}")
        return super().reg2bus(rw)


class Transfers(uvm_subscriber):
    """Counts and prints every transfer the APB monitor sees complete."""

    def build_phase(self):
        self.n = 0

    def write(self, t):
        self.n += 1
        say(f"  bus, cycle {t.cycle}: {t}")


class RegEnv(uvm_env):
    def build_phase(self):
        self.apb = ApbAgent.create("apb", self)
        self.bus = Transfers.create("bus", self)
        self.regs = RouterRegs()
        self.regs.reset("HARD")
        self.adapter = SayAdapter()

    def connect_phase(self):
        self.apb.mon.ap.connect(self.bus.analysis_export)
        self.regs.map.set_sequencer(self.apb.sqr, self.adapter)


class RegApiBase(RouterBaseTest):
    """Resets the router, runs body(), then waits for the bus to go quiet.
    BaseTest's error counter stays off the RegModel logger here: the tests
    make pyuvm log errors on purpose, and print them instead."""

    def build_phase(self):
        super().build_phase()
        self.env = RegEnv("env", self)

    def _count_errors(self):
        super()._count_errors()
        rm = logging.getLogger("RegModel")
        rm.removeHandler(self.errors)
        if not any(isinstance(h, SayRegModel) for h in rm.handlers):
            rm.addHandler(SayRegModel())
        rm.propagate = False

    async def run_phase(self):
        self.raise_objection()
        await self.reset()
        await self.body(self.env.regs, self.env.regs.map)
        await self.cycles(4)
        self.drop_objection()

    async def body(self, regs, map_):
        pass


# ── the tests ────────────────────────────────────────────────────────────────

@pyuvm.test()
class RegPolicyTest(RegApiBase):
    async def body(self, regs, map_):
        say(f"pyuvm {pyuvm.__version__}")

        say("predict() on a 4-bit field of each policy. The reset value is 0x5; before each call")
        say("the mirror is put at 0xc with UVM_PREDICT_DIRECT.")
        say("  policy    WRITE of 0xa    READ of 0x3")
        blk = uvm_reg_block("blk")
        pblk = uvm_reg_block("pblk")
        pm = pblk.create_map("pm", 0, 4, LE)
        pregs = [built(OneFieldReg(f"R_{p}", p), pblk) for p in POLICIES]
        for i, r in enumerate(pregs):
            pm.add_reg(r, 4 * i, "RW")
        pblk.lock_model()
        for p, r in zip(POLICIES, pregs):
            r.reset()
            r.predict(0xC, kind=DIRECT)
            r.predict(0xA, kind=WRITE)
            w = r.get_mirrored_value()
            r.reset()
            r.predict(0xC, kind=DIRECT)
            r.predict(0x3, kind=READ)
            say(f"  {p:<9} {w:#5x}           {r.get_mirrored_value():#5x}")

        st = regs.STATUS
        st.predict(0x7, kind=DIRECT)
        st.predict(0x1, kind=WRITE)
        say(f"STATUS at 0x7, then predict(0x1, kind=UVM_PREDICT_WRITE): {mirror_of(st):#x}")
        st.predict(0x7, kind=DIRECT)
        st.predict(0x1, kind=WRITE, path=uvm_door_e.UVM_BACKDOOR)
        say("STATUS at 0x7, then predict(0x1, kind=UVM_PREDICT_WRITE, path=uvm_door_e.UVM_BACKDOOR): "
            f"{mirror_of(st):#x}")
        st.predict(0x7, kind=DIRECT)
        tryit("STATUS at 0x7, then predict(0x1, UVM_PREDICT_WRITE)",
              lambda: st.predict(0x1, WRITE))
        say(f"  STATUS's mirror after that: {mirror_of(st):#x}")
        tryit("STATUS.get_mirrored_value()", lambda: hex(st.get_mirrored_value()))

        tryit('a field configured with "rw"',
              lambda: built(OneFieldReg("LOWER", "rw", reset=0, size=1), blk).F.get_access())
        tryit('a field configured with "W1c"',
              lambda: built(OneFieldReg("TYPO", "W1c", reset=0, size=1), blk).F.get_access())
        tryit("configure() with six arguments",
              lambda: uvm_reg_field("F").configure(OneFieldReg("SIX"), 1, 0, "RW", False, 0))
        tryit("a 1-bit field with reset value 2",
              lambda: built(OneFieldReg("BIG", "RW", reset=2, size=1), blk).get_reset())
        tryit("a field of size 0",
              lambda: built(OneFieldReg("ZERO", "RW", reset=0, size=0), blk).F.get_n_bits())
        tryit("a 40-bit field in a 32-bit register",
              lambda: built(OneFieldReg("WIDE", "RW", reset=0, size=40), blk).F.get_n_bits())
        tryit("STATUS's fields configured from bit 1 down: the fields in order",
              lambda: [f.get_name() for f in built(
                  TwoFieldReg("STATUS", [("FULL", 1, 1), ("NOROUTE", 0, 1)]), blk).get_fields()])
        tryit("two fields over bit 1",
              lambda: built(TwoFieldReg("OVL", [("A", 0, 2), ("B", 1, 2)]), blk).get_name())
        xblk = uvm_reg_block("xblk")
        m = xblk.create_map("m", 0, 4, LE)
        r = built(OneFieldReg("R", "RW"), xblk)
        tryit('add_reg(reg, 0x0, "XX")', lambda: m.add_reg(r, 0x0, "XX"))
        xblk.lock_model()
        tryit("  then F.get_access(map)", lambda: r.F.get_access(m))
        tryit('regs.reset("SOFT"), then CTRL.get_reset("SOFT")',
              lambda: (regs.reset("SOFT"), hex(regs.CTRL.get_reset("SOFT")))[1])
        tryit('add_hdl_path("dut.u_regs") on the block', lambda: regs.add_hdl_path("dut.u_regs"))
        tryit('uvm_mem("mem", 16, 32)', lambda: uvm_mem("mem", 16, 32).get_size())
        tryit('uvm_reg_predictor("predictor", self)', lambda: uvm_reg_predictor("predictor", self))

        for cls, names in (
                (uvm_reg, ("read", "write", "predict", "get_mirrored_value", "set", "get",
                           "reset", "mirror", "update", "needs_update", "peek", "poke",
                           "get_reset", "get_n_bits", "get_reg_size")),
                (uvm_reg_field, ("predict", "get_mirrored_value", "get_reset", "get", "set",
                                 "reset", "is_volatile", "get_access")),
                (uvm_reg_map, ("set_sequencer", "set_adapter", "set_predictor", "reset",
                               "get_registers", "get_reg_by_offset", "set_auto_predict",
                               "set_check_on_read")),
                (uvm_reg_block, ("create_map", "lock_model", "get_registers", "get_reg_by_name",
                                 "mirror", "update", "reset"))):
            has = [n for n in names if hasattr(cls, n)]
            lacks = [n for n in names if not hasattr(cls, n)]
            say(f"{cls.__name__} has {', '.join(has)}; it has no {', '.join(lacks) or '-'}")
        names = ("uvm_reg_predictor", "uvm_reg_sequence", "uvm_reg_frontdoor",
                 "uvm_reg_hw_reset_seq", "uvm_reg_bit_bash_seq", "uvm_reg_access_seq",
                 "uvm_reg_mem_built_in_seq")
        say(f"in pyuvm: {', '.join(n for n in names if hasattr(pyuvm, n))}; "
            f"not in pyuvm: {', '.join(n for n in names if not hasattr(pyuvm, n))}")


@pyuvm.test()
class RegOpsTest(RegApiBase):
    async def body(self, regs, map_):
        bus = self.env.bus
        say(f"ID's mirror before the read: {regs.ID.get_mirrored_value():#x}")
        await attempt("ID.read(uvm_door_e.UVM_FRONTDOOR, map)", regs.ID.read(FD, map_))
        say(f"ID's mirror after the read: {regs.ID.get_mirrored_value():#x}")
        await attempt("CTRL.write(0x1, uvm_door_e.UVM_FRONTDOOR, map)",
                      regs.CTRL.write(0x1, FD, map_))
        say(f"CTRL's mirror after the write: {regs.CTRL.get_mirrored_value():#x}")
        await attempt("CTRL.read(map, uvm_door_e.UVM_FRONTDOOR), pyuvm 4's order",
                      regs.CTRL.read(map_, FD))
        await attempt("CTRL.read()", regs.CTRL.read())
        await attempt("CTRL.mirror(uvm_check_e.UVM_CHECK, uvm_door_e.UVM_FRONTDOOR, map)",
                      regs.CTRL.mirror(uvm_check_e.UVM_CHECK, FD, map_))
        say(f"CTRL's mirror after mirror(): {regs.CTRL.get_mirrored_value():#x}")
        regs.INT_EN.set(0x5)
        say(f"INT_EN.set(0x5): get() is {regs.INT_EN.get():#x}, "
            f"get_mirrored_value() is {regs.INT_EN.get_mirrored_value():#x}, "
            f"needs_update() is {regs.INT_EN.needs_update()}")
        n0 = bus.n
        await attempt("INT_EN.update()", regs.INT_EN.update())
        say(f"  transfers on the bus during that update: {bus.n - n0}; "
            f"INT_EN's mirror after it: {regs.INT_EN.get_mirrored_value():#x}")
        await attempt("ROUTE0.write(0x1ff, ...), a value wider than ROUTE0's fields",
                      regs.ROUTE0.write(0x1FF, FD, map_))
        await attempt("ROUTE0.read(...)", regs.ROUTE0.read(FD, map_))
        await attempt("STATUS.read(...)", regs.STATUS.read(FD, map_))


@pyuvm.test()
class RegTwoOpsTest(RegApiBase):
    async def body(self, regs, map_):
        t1 = cocotb.start_soon(attempt("CTRL.write(0x1, ...), started first",
                                       regs.CTRL.write(0x1, FD, map_)))
        t2 = cocotb.start_soon(attempt("CTRL.write(0x0, ...), started in the same time step",
                                       regs.CTRL.write(0x0, FD, map_)))
        await t1
        await t2
        t3 = cocotb.start_soon(attempt("CTRL.write(0x1, ...)", regs.CTRL.write(0x1, FD, map_)))
        await self.cycles(1)
        t4 = cocotb.start_soon(attempt("CTRL.read(...), one cycle into that write",
                                       regs.CTRL.read(FD, map_)))
        await t3
        await t4
        t5 = cocotb.start_soon(attempt("CTRL.write(0x0, ...)", regs.CTRL.write(0x0, FD, map_)))
        t6 = cocotb.start_soon(attempt("INT_EN.write(0x7, ...), started in the same time step",
                                       regs.INT_EN.write(0x7, FD, map_)))
        await t5
        await t6
        t7 = cocotb.start_soon(attempt("CTRL.write(0x1, ...)", regs.CTRL.write(0x1, FD, map_)))
        await self.cycles(1)
        tryit("CTRL.predict(0x0, kind=UVM_PREDICT_DIRECT), one cycle into that write",
              lambda: regs.CTRL.predict(0x0, kind=DIRECT))
        tryit("CTRL.predict(0x0, kind=UVM_PREDICT_WRITE), in the same cycle",
              lambda: regs.CTRL.predict(0x0, kind=WRITE))
        await t7
        await attempt("CTRL.read(...) after all that", regs.CTRL.read(FD, map_))


@pyuvm.test()
class RegBackdoorTest(RegApiBase):
    async def body(self, regs, map_):
        await attempt("CTRL.read(uvm_door_e.UVM_BACKDOOR, map)",
                      regs.CTRL.read(uvm_door_e.UVM_BACKDOOR, map_))
        await attempt("CTRL.read(uvm_door_e.UVM_FRONTDOOR, map) after that",
                      regs.CTRL.read(FD, map_))
        await attempt("INT_EN.write(0x1, uvm_door_e.UVM_BACKDOOR, map)",
                      regs.INT_EN.write(0x1, uvm_door_e.UVM_BACKDOOR, map_))
        await attempt("ROUTE0.read(uvm_door_e.UVM_PREDICT, map)",
                      regs.ROUTE0.read(uvm_door_e.UVM_PREDICT, map_))
        await attempt("CTRL.peek()", regs.CTRL.peek())
        await attempt("CTRL.poke(0x1)", regs.CTRL.poke(0x1))
        say(f"transfers on the bus: {self.env.bus.n}")


@pyuvm.test()
class RegAutoPredictTest(RegApiBase):
    async def body(self, regs, map_):
        say(f"map.get_auto_predict(): {map_.get_auto_predict()}, "
            f"map.get_check_on_read(): {map_.get_check_on_read()}")
        map_.set_auto_predict(True)
        await attempt("with map.set_auto_predict(True): CTRL.write(0x1, ...)",
                      regs.CTRL.write(0x1, FD, map_))
        say(f"  CTRL's mirror after it: {regs.CTRL.get_mirrored_value():#x}")
        await attempt("STATUS.read(...)", regs.STATUS.read(FD, map_))
        say(f"  STATUS's mirror after it: {mirror_of(regs.STATUS):#x}")
        map_.set_check_on_read(True)
        regs.INT_EN.predict(0x3, kind=DIRECT)
        await attempt("with map.set_check_on_read(True) too, INT_EN at 0, its mirror put at 0x3: "
                      "INT_EN.read(...)", regs.INT_EN.read(FD, map_))
        say(f"  INT_EN's mirror after it: {regs.INT_EN.get_mirrored_value():#x}")
        regs.LEVEL.predict(0x1, kind=DIRECT)
        await attempt("the same, LEVEL (every field volatile) put at 0x1: LEVEL.read(...)",
                      regs.LEVEL.read(FD, map_))
        map_.set_check_on_read(False)
        map_.set_auto_predict(False)


class AddrRegs(uvm_reg_block):
    """Registers whose addresses and rights test the map."""

    def __init__(self, name="addr_regs", lock=True):
        super().__init__(name)
        self.map = self.create_map("map", 0x20, 4, LE)
        self.A = built(OneFieldReg("A"), self)
        self.map.add_reg(self.A, 0x4, "RW")
        self.B = built(OneFieldReg("B"), self)
        self.map.add_reg(self.B, 0x8, "RO")
        if lock:
            self.lock_model()


class SameAddrRegs(uvm_reg_block):
    def __init__(self, name="same_addr_regs"):
        super().__init__(name)
        self.map = self.create_map("map", 0, 4, LE)
        self.C = built(OneFieldReg("C"), self)
        self.map.add_reg(self.C, 0x4, "RW")
        self.D = built(OneFieldReg("D"), self)
        self.map.add_reg(self.D, 0x4, "RW")
        self.lock_model()


@pyuvm.test()
class RegAddrTest(RegApiBase):
    async def body(self, regs, map_):
        a = AddrRegs()
        a.map.set_sequencer(self.env.apb.sqr, self.env.adapter)
        say("create_map(\"map\", 0x20, 4, UVM_LITTLE_ENDIAN); A at 0x4, B at 0x8 with rights RO")
        tryit("A.get_offset(map), A.get_address(map)",
              lambda: (hex(a.A.get_offset(a.map)), hex(a.A.get_address(a.map))))
        await attempt("A.read(...)", a.A.read(FD, a.map))
        await attempt("B.read(...)", a.B.read(FD, a.map))
        await attempt("B.write(0x1, ...)", a.B.write(0x1, FD, a.map))
        tryit("map.get_reg_by_offset(0x28).get_name()", lambda: a.map.get_reg_by_offset(0x28).get_name())
        tryit("map.get_reg_by_offset(0x8).get_name()",
              lambda: a.map.get_reg_by_offset(0x8).get_name())
        tryit("map.get_reg_by_offset(0xc)", lambda: a.map.get_reg_by_offset(0xC))
        u = AddrRegs("unlocked", lock=False)
        tryit("map.get_reg_by_offset(0x4) on a block that isn't locked",
              lambda: u.map.get_reg_by_offset(0x4))
        tryit("two registers at 0x4: lock_model(), then get_reg_by_offset(0x4).get_name()",
              lambda: SameAddrRegs().map.get_reg_by_offset(0x4).get_name())
        m = uvm_reg_block("nomap_blk").create_map("map", 0, 4, LE)
        r = built(OneFieldReg("E"), m.get_parent())
        m.add_reg(r, 0x0, "RW")
        m.get_parent().lock_model()
        await attempt("E.write(0x1, ...) through a map with no sequencer",
                      r.write(0x1, FD, m))
