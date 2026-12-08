"""
DD105-B: build a lab's register model on its own, before any verdict.

    python3 regcheck.py --lab-dir <lab> --model tb/router_ral.py:RouterRegs [--py-path a:b]
    make regcheck                                    (the lab's REG_MODEL)

pyuvm 5.0.0 checks a register model as it builds it, and reports what it
finds as an error on its "RegModel" logger: two fields that overlap give
`Field B overlaps field A in register R`. BaseTest counts those errors as it
counts a scoreboard's, so in a test a broken model would end in the same
AssertionError as a check that fired, and would be graded as a caught bug.
check.py, regress.py and hunt.py therefore run this first, outside the
simulator, and stop with this script's message if the model doesn't build.

It also refuses a model that builds but can't be used: one with a warning
from pyuvm as it builds (two registers at one address, say), one with no
map holding registers, and one whose block isn't locked. pyuvm's map works
out each register's address only in lock_model(), and until then
get_reg_by_offset() finds no register at all.

Exit status 0 if the model builds, 1 if it doesn't, 2 for a usage problem.
"""

import argparse
import importlib.util
import logging
import os
import sys

REG_MODEL_LOGGER = "RegModel"


class Records(logging.Handler):
    """Keeps every record at WARNING or above."""

    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def load(lab_dir, model, py_path):
    """The class named by <file>:<class>, imported from the lab."""
    if ":" not in model:
        raise SystemExit(f"REG_MODEL={model!r}: write it as <file>:<class>, "
                         "for example tb/router_ral.py:RouterRegs")
    path, cls_name = model.rsplit(":", 1)
    path = path if os.path.isabs(path) else os.path.join(lab_dir, path)
    for d in reversed([p for p in py_path.split(":") if p]):
        sys.path.insert(0, d if os.path.isabs(d) else os.path.join(lab_dir, d))
    name = os.path.splitext(os.path.basename(path))[0]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None:
        raise SystemExit(f"REG_MODEL: no such file {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    try:
        return getattr(mod, cls_name)
    except AttributeError:
        raise SystemExit(f"REG_MODEL: {os.path.relpath(path, lab_dir)} has no class {cls_name}")


def registers(block):
    """[(name, offset, reg)] for every register in every map of the block."""
    out = []
    for m in block.get_maps():
        for reg in m.get_registers():
            out.append((reg.get_name(), reg.get_offset(m), reg))
    return out


def main():
    ap = argparse.ArgumentParser(description="DD105-B: build a register model on its own")
    ap.add_argument("--lab-dir", default=os.getcwd())
    ap.add_argument("--model", default="", help="<file>:<class>, relative to the lab")
    ap.add_argument("--py-path", default="", help="folders for imports, separated by ':'")
    ap.add_argument("--python-bin", default="", help="ignored here; make passes it")
    a = ap.parse_args()
    if not a.model:
        print(" This lab sets no REG_MODEL, so there is no register model to build.")
        return 0

    print(f" REGCHECK  {a.model}")
    seen = Records()
    reg_logger = logging.getLogger(REG_MODEL_LOGGER)
    reg_logger.addHandler(seen)
    reg_logger.propagate = False                     # we print what it says, once
    try:
        cls = load(a.lab_dir, a.model, a.py_path)
        block = cls()
        regs = registers(block)
    except SystemExit:
        raise
    except BaseException as e:                       # noqa: BLE001 -- any failure is the answer
        first = str(e).strip().splitlines()[0] if str(e).strip() else "(no message)"
        print(f"   the model doesn't build: {type(e).__name__}: {first}")
        return 1
    finally:
        reg_logger.removeHandler(seen)

    errors = [r for r in seen.records if r.levelno >= logging.ERROR]
    if errors:
        print(f"   the model doesn't build: pyuvm logged {len(errors)} "
              f"error{'' if len(errors) == 1 else 's'}, the first: {errors[0].getMessage()}")
        return 1
    problems = [f"pyuvm warned: {r.getMessage()}" for r in seen.records]
    if not regs:
        problems.append("the model has no map with registers in it (create_map(), add_reg())")
    elif not block.is_locked():
        problems.append("the block isn't locked: call self.lock_model() once every register is "
                        "in the map; until then the map finds no register by its address")
    for p in problems:
        print(f"   {p}")
    if problems:
        return 1
    for name, offset, reg in sorted(regs, key=lambda r: r[1]):
        fields = ", ".join(f"{f.get_name()}[{f.get_lsb_pos() + f.get_n_bits() - 1}:{f.get_lsb_pos()}] "
                           f"{f.get_access()}" for f in reg.get_fields())
        print(f"   {hex(offset):>5}  {name:<10} {fields}")
    print(f"   the model builds: {len(regs)} registers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
