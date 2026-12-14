"""
SELFTEST FIXTURES -- register models for regcheck.py, each broken in one way
except GoodRegs. Not course material.

    OverlapRegs   two fields of one register overlap: pyuvm logs an error
    UnlockedRegs  never calls lock_model(), so the map finds no register by
                  its address
    SameAddrRegs  two registers added at one address: pyuvm logs a warning
                  when the block is locked
    GoodRegs      builds
"""

from pyuvm import uvm_endianness_e, uvm_reg, uvm_reg_block, uvm_reg_field


class _Reg(uvm_reg):
    FIELDS = [("A", 0, 4), ("B", 4, 4)]

    def __init__(self, name="R"):
        super().__init__(name, 32)

    def build(self):
        for fname, lsb, size in self.FIELDS:
            f = uvm_reg_field(fname)
            f.configure(self, size, lsb, "RW", False, 0, True, False, False)
            setattr(self, fname, f)


class _OverlapReg(_Reg):
    FIELDS = [("A", 0, 4), ("B", 2, 4)]


class _Block(uvm_reg_block):
    REG, ADDRS, LOCK = _Reg, (0x4,), True

    def __init__(self, name="st_regs"):
        super().__init__(name)
        self.map = self.create_map("map", 0, 4, uvm_endianness_e.UVM_LITTLE_ENDIAN)
        for n, addr in enumerate(self.ADDRS):
            r = self.REG(f"R{n}" if n else "R")
            r.configure(self)
            r.build()
            self.map.add_reg(r, addr, "RW")
            setattr(self, r.get_name(), r)
        if self.LOCK:
            self.lock_model()


class GoodRegs(_Block):
    pass


class OverlapRegs(_Block):
    REG = _OverlapReg


class UnlockedRegs(_Block):
    LOCK = False


class SameAddrRegs(_Block):
    ADDRS = (0x4, 0x4)
