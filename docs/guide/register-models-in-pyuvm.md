# Register models in pyuvm

This page answers: *what does a register model know about a design's registers, what does pyuvm's
register layer do for you, and what do you have to write yourself?*

Up to the end of Lab 05, your testbench reached the router's registers with raw APB transfers. In
the virtual sequence, `route()` and `ctrl()` write the routing table and `CTRL`, and
`rd(DROP_CNT)` reads the two drop counters. The scoreboard checked reads of one register, `DROP_CNT`, and nothing
in the testbench read any of the other nine. So the testbench had no way to notice a register that
reset to the wrong value, or one that read back with its fields swapped.
Two of the five bugs planted in [Lab 06](../labs/lab-06-the-register-block-overview.md) are of
those kinds (B14 and B03), and your Lab 05 testbench misses all five. In that lab you'll give the
testbench a **register model**. That is a set of pyuvm objects that describes every register and
field the way the specification's [Register map](../reference/router-spec.md#register-map) does,
and it can turn an operation such as "write 1 to `CTRL.EN`" into an APB transfer.

pyuvm 5.0.0 has classes for the model, for the map that places its registers at their addresses, and
for the adapter that turns a register operation into a bus item. It can keep the model's copy of a
register up to date after the model's own operations, but nothing in it follows the transfers that
go around the model, and it has none of the ready-made register sequences that SystemVerilog UVM's
library has. So in Lab 06 you also write a predictor, a reset sequence and a bit-bash sequence. We
wrote a small register block for this page, `regblk`, and a pyuvm testbench for it with a register
model, an adapter and a predictor. Both are in
[`guide-examples/register-models-in-pyuvm/`](https://github.com/uoftasic/dd105-b/tree/main/guide-examples/register-models-in-pyuvm),
and the sections below use them to show how the pieces work together, and what happens when one of
them is missing.

## The example block

`regblk` has four 16-bit registers on a simple bus. Each transfer takes one cycle, in which `sel`
is 1. The block answers in that same cycle, and a write takes effect at the rising edge that ends
it.

| Address | Register | Access | Fields |
|---|---|---|---|
| `0x0` | `ID` | RO | [15:0], reads `105B` |
| `0x4` | `CTRL` | RW | [0] `EN`, [3:1] `MODE`; resets to 0 |
| `0x8` | `FLAGS` | W1C | [0] `OVF`, set by a pulse on `ev_ovf`; [1] `ERR`, set by a pulse on `ev_err` |
| `0xC` | `COUNT` | WC | [7:0], the number of events (cycles with a pulse on `ev_ovf` or `ev_err`) since the last write; any write clears it |

Apart from a reset, only a write changes `CTRL`, so it holds whatever the testbench last wrote to
it. `FLAGS` and `COUNT` change on their own whenever the design sees an event, the way the router's
`STATUS` and `DROP_CNT` do. A register model has to treat the two kinds of register differently, as
the sections on prediction and on volatile fields show.

## Fields, registers and the map

Each register is a subclass of `uvm_reg`, and its `build()` creates the register's fields and
configures each one. This is `CTRL`'s:

```python
class CtrlReg(uvm_reg):
    def __init__(self, name="CTRL"):
        super().__init__(name, 16)

    def build(self):
        self.EN = uvm_reg_field("EN")
        self.EN.configure(self, 1, 0, "RW", False, 0, True, False, False)
        self.MODE = uvm_reg_field("MODE")
        self.MODE.configure(self, 3, 1, "RW", False, 0, True, False, False)
```

The 16 is the register's width in bits. A field's `configure()` takes nine arguments, the same
nine as in SystemVerilog UVM. The first six are the register it belongs to, its width in bits, its
lowest bit, its access policy, whether it's **volatile** (changed by the design on its own), and
its reset value. The last three say that the field has a reset value, that it isn't randomized,
and that it can't be accessed apart from the rest of its register; they're `True, False, False`
for every field in this course. Both fields of `FLAGS` are configured as `"W1C"` with volatile
set to `True`, and the field in `COUNT` as `"WC"`, also volatile.

pyuvm doesn't raise an exception when a model is wrong. It logs an error on a logger of its own,
`RegModel`, and goes on. Two fields that share a bit log `Field A overlaps field B in register R`,
and an access policy that it doesn't know logs an error and becomes `NOACCESS`. When we configured
a field with `"W1c"`, a typo for `"W1C"`, pyuvm logged:

```text
RegModel ERROR: Access policy 'W1c' for field 'scratch.TYPO.F' is not a defined field. setting to 'NOACCESS'
```

The course's `BaseTest` counts the errors logged on `RegModel`, so an error like these fails the
test it happens in.

The register block creates the four registers, adds each one to the block's map at its address,
and then locks the model:

```python
class RegBlk(uvm_reg_block):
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
```

`create_map()` takes the map's base address, which is added to every register's address, the
width of the bus in bytes (2 for `regblk`'s 16-bit bus), and the byte order. A register's
`configure()` puts it in the block, and `build()` makes its fields; pyuvm doesn't call `build()`
for you. `add_reg()` places the register in the map at its address, an `int`, with the rights the
map gives it. `"RO"` rights make the map refuse a write to `ID` through the model: the write logs
an error and returns `UVM_NOT_OK`, and nothing reaches the bus. `lock_model()` says that the model
is complete. The map works out which register sits at which address only when the block is locked,
so the predictor below, which looks a register up by its address with `map.get_reg_by_offset()`,
finds nothing in a block that isn't locked. (Each lookup logs an error and returns `None`.)

In a lab that has a register model, `make regcheck` builds the model outside the simulator. It
stops with a message if pyuvm logs an error while it builds, if the block isn't locked, or if two
registers share an address. The graders run the same check before any verdict. The listing shows
each field's access policy, so a typo such as `"W1c"` shows up there as `NOACCESS`. For `regblk`
it printed:

```text
 REGCHECK  test_regblk.py:RegBlk
     0x0  ID         ID[15:0] RO
     0x4  CTRL       EN[0:0] RW, MODE[3:1] RW
     0x8  FLAGS      OVF[0:0] W1C, ERR[1:1] W1C
     0xc  COUNT      COUNT[7:0] WC
   the model builds: 4 registers
```

For every field, the model keeps a **mirror**, which is the value that the model believes the
design holds in that field right now. A register's `get_mirrored_value()` puts the mirrors of its
fields together into one value.

## From a register operation to a transfer

Suppose a test calls `regs.CTRL.write(0x0005, uvm_door_e.UVM_FRONTDOOR, regs.map)`. The call returns
a `uvm_status_e`, either `UVM_IS_OK` or `UVM_NOT_OK`. (`read(uvm_door_e.UVM_FRONTDOOR, regs.map)`
returns the status and the value read.) The map turns the call into a register operation, here a
write of `0005` to address 4, and hands the operation to an **adapter**. The adapter's `reg2bus()`
turns the operation into the sequence item that your bus agent uses, and the map starts that item on
the agent's sequencer, so it goes through the same driver as every other transfer. When the driver
has called `item_done()`, the map calls the adapter's `bus2reg()` with the same item, and
`bus2reg()` fills in the operation's data and status from it. Here is the example's adapter:

```python
class BusAdapter(uvm_reg_adapter):
    def reg2bus(self, rw):
        """rw.addr is the register's address, an int."""
        write = rw.kind == uvm_access_e.UVM_WRITE
        return BusItem("reg", write, rw.addr, rw.data if write else 0)

    def bus2reg(self, t, rw):
        rw.kind = uvm_access_e.UVM_WRITE if t.write else uvm_access_e.UVM_READ
        rw.data = t.wdata if t.write else t.rdata
        rw.status = uvm_status_e.UVM_IS_OK
```

pyuvm's registers and map don't look inside a bus item, so on the path from `write()` or `read()`
to the bus, these two methods are the only code that depends on what your bus looks like. (The
predictor later on this page reads bus items too, the ones the monitor reports.) The environment
gives the map its sequencer and its adapter in one call, `map.set_sequencer(sequencer, adapter)`.
In Lab 06, Part 2 you'll write the two methods for the router's APB agent, and there `bus2reg()`
also has to report a transfer that ended with `PSLVERR` as `UVM_NOT_OK`.

![The register model, the path of its operations, and the predictor that keeps its mirror up to date](../assets/img/register-model-paths.svg){width=720 fig-alt="A block diagram. On the left is the register model, which holds the mirror. An arrow labelled write and read goes from the model to the map, and further arrows carry the operation on through the adapter, with reg2bus and bus2reg, to the sequencer as a bus item, then to the driver and along the bus into the design. A box labelled raw sequence has its own arrow straight to the sequencer, so its transfers never pass through the model. The bus has a tap down to a monitor, which sends every transfer to a box labelled your predictor, and an arrow labelled predict goes from the predictor back up to the register model."}

## Keeping the mirror

The model's mirror follows the bus only if something tells the model about each transfer, by
calling a register's `predict()` with the value written or read. The map can do that itself after
each operation it sends, which is called auto-predict, and you turn it on with
`map.set_auto_predict(True)`. Auto-predict sees only the model's own operations, though, so a
transfer that goes around the model leaves the mirror behind. In SystemVerilog UVM the other way
is a `uvm_reg_predictor` on the bus monitor, but pyuvm 5.0.0's `uvm_reg_predictor` can't be made:
its constructor raises. So you write a **predictor** of your own, a `uvm_subscriber` connected to
the bus monitor's analysis port. It sees every transfer the monitor reports, whoever started it,
and calls `predict()` on the register at that transfer's address.

Our example's `RegMirrorTest` writes `0005` to `CTRL` through the model, then writes `000b` with a
raw bus sequence that goes around the model, the way Lab 05's `wr()` does. Then it reads `CTRL`
through the model and compares the value read with what the mirror held before the read. We ran it
three times, with `+PREDICT=` choosing how the mirror is kept each time:

| `+PREDICT=` | Mirror after the model's write | After the raw write | The read of `000b` against the mirror |
|---|---|---|---|
| `predictor` | `0005` | `000b` | match |
| `none` | `0000` | `0000` | `MISMATCH` |
| `auto` | `0005` | `0005` | `MISMATCH` |

With no predictor, even the model's own write left the mirror at its reset value, `0000`, and the
read of `000b` didn't match. `regblk` ran with no bug switched on, so the design was right, and a
comparison that fails on a correct design means the testbench is wrong. (`RegMirrorTest` only logs
`MISMATCH`, so those runs still ended `ok`.) With auto-predict, the model's own write reached the
mirror, and after the raw write it still held `0005`. Only the predictor kept up with both, so this
testbench needs it. In Lab 06, Part 3 you write one for the router and connect it to the APB
monitor, which the scoreboard already listens to.

## Kinds of prediction

`predict()` takes the value and a kind, which says what to do with the value. `UVM_PREDICT_WRITE`
means the value was written, so each field takes what its access policy gives it.
`UVM_PREDICT_READ` means the value was read. `UVM_PREDICT_DIRECT` means the mirror takes the value
as it is. `RegPredictTest` calls `predict()` on the mirrors of all four of the example's
registers, with no bus transfers at all. It printed:

```text
[RAL] FLAGS (W1C), after the reset: 0x0
[RAL]   then predict(0x3, UVM_PREDICT_DIRECT)     0x3
[RAL]   then predict(0x1, UVM_PREDICT_WRITE)      0x2
[RAL]   then predict(0x2, UVM_PREDICT_READ)       0x2
[RAL]   then predict(0x0, UVM_PREDICT_DIRECT)     0x0
[RAL] COUNT (WC), after the reset: 0x0
[RAL]   then predict(0x2a, UVM_PREDICT_DIRECT)    0x2a
[RAL]   then predict(0x5, UVM_PREDICT_WRITE)      0x0
[RAL]   then predict(0x2a, UVM_PREDICT_READ)      0x2a
[RAL] CTRL (RW), after the reset: 0x0
[RAL]   then predict(0xb, UVM_PREDICT_WRITE)      0xb
[RAL]   then predict(0x5, UVM_PREDICT_READ)       0x5
[RAL] ID (RO), after the reset: 0x105b
[RAL]   then predict(0x1234, UVM_PREDICT_WRITE)   0x105b
```

The write predictions follow the access policies. Writing `0x1` to `FLAGS` clears only `OVF`, any
write clears `COUNT`, a write to `CTRL` sets it to the value written, and `ID` ignores a write. A
read prediction takes the value read under all four of these policies: reading a `W1C` or `WC` field
doesn't change it, so the value read is what the design holds. (A policy whose reads clear or set
the field, such as `RC`, would give 0 or all ones instead.) `UVM_PREDICT_DIRECT` takes the value as
it is.

`UVM_PREDICT_READ` and `UVM_PREDICT_DIRECT` give the same mirror after these reads, but they
differ in one case that matters to a predictor. While a register's own `read()` or `write()` is on
the bus, pyuvm skips a `UVM_PREDICT_DIRECT` on that register, logs a warning, and leaves the mirror
as it was. A predictor on the bus monitor sees the model's own transfers at just that time:

```text
[RAL]   RegModel WARNING: Trying to predict value of register 'CTRL' while it is being accessed
[RAL] predict(0x0, DIRECT) on CTRL during a write returned True
```

`predict()` still returned `True`, so nothing but the warning shows that the mirror missed the
value. That's why the example's predictor uses `UVM_PREDICT_READ` after a read, and Lab 06, Part 3
has you find the same thing on the router.

## Volatile fields

`FLAGS` is set by the design, so the model can't know its value until something reads it. In the
run with the predictor, `RegMirrorTest` pulses the design's `ev_ovf` input, which sets `FLAGS.OVF`,
and then reads `FLAGS` through the model:

```text
[RAL] after an overflow event, the mirror of FLAGS holds 0000
[RAL] read FLAGS through the model: 0001; the mirror now holds 0001
```

The mirror said `0000` while the design held `0001`, and only the read brought it up to date. A
mirror of a volatile field is out of date whenever the design has changed the field since the last
read, so nothing should compare a read of a volatile field with its mirror. pyuvm follows the same
rule in two places. A field's `get_mirrored_value()` logs a warning every time it's called on a
volatile field:

```text
[RAL]   RegModel WARNING: Mirrored value returned for volatile field 'regs.FLAGS.OVF', register 'regs.FLAGS' may not reflect the actual current value.
[RAL]   RegModel WARNING: Mirrored value returned for volatile field 'regs.FLAGS.ERR', register 'regs.FLAGS' may not reflect the actual current value.
[RAL] FLAGS.get_mirrored_value(): 0000
```

And a register's `mirror()`, which reads the register and can compare the value read with the
mirror, leaves the volatile fields out of the comparison. After a raw write of `0007` to `CTRL`, we
set `CTRL`'s mirror to `0003` by hand and called `mirror(uvm_check_e.UVM_CHECK, ...)`:

```text
[RAL]   RegModel ERROR: Register 'regs.CTRL' value read from DUT (0x7) does not match mirrored value (0x3)
[RAL] mirror(UVM_CHECK) of CTRL returned UVM_IS_OK; the mirror now holds 0007
```

pyuvm's `mirror()` compares only the bits that belong to a field; SystemVerilog UVM's also compares
the bits that belong to no field. In Lab 06 your predictor does the comparing, on every read it
sees, whoever started it. It compares the value read with the mirror outside the volatile fields,
reserved bits included. Every field of the router's `STATUS`, `DROP_CNT` and `LEVEL` is volatile,
so in those three registers the predictor checks only the reserved bits. The Lab 06 scoreboard
checks `STATUS` instead. It keeps its own copies of `STATUS` and `INT_EN`, updates both cycle by
cycle the way the router does, and checks every `STATUS` read and the `irq` output against them.

## One operation per register at a time

Each register holds a lock while an operation on it runs, so when two coroutines wrote `CTRL` at
once, the second write waited for the first:

```text
[RAL] two writes to CTRL at once: the first UVM_IS_OK at 30 ns; the second UVM_IS_OK at 50 ns
```

SystemVerilog UVM does the same. A register's `reset()`, though, releases the lock even while an
operation holds it. In SystemVerilog UVM the reset also kills that operation; in pyuvm the
operation goes on, and raises an exception when it ends:

```text
[RAL] regs.reset() during a write to CTRL: the write raised RuntimeError: Attempt to release an unacquired Lock
```

A `RuntimeError` isn't a check, so the course's grader calls a run that raises it BROKEN. The
router can be reset while a register operation is on the bus, so Lab 06 resets the mirror field
by field instead, with a helper, `reset_mirror()`, that leaves the registers' locks alone.

## Pieces pyuvm doesn't have

The example's `RegQuirksTest` found that pyuvm 5.0.0 doesn't have these parts of SystemVerilog
UVM's register layer:

- A back-door read, which reads a register through the signal that holds it instead of over the
  bus, raised `NotImplementedError`. So do a back-door write, `peek()` and `poke()`.
- It has none of `uvm_reg_hw_reset_seq`, `uvm_reg_bit_bash_seq` and `uvm_reg_access_seq`, and its
  `uvm_reg_predictor` raises an exception when you make one.

It does have these three methods of a SystemVerilog UVM register: `mirror()`, which reads a register
and can compare the value with the mirror; `set()`, which records the value you want a register to
have; and `update()`, which writes the register only if that value differs from the mirror.

So in Lab 06 you write three pieces that a SystemVerilog UVM student gets from the library: the
predictor described above, a reset sequence and a bit-bash sequence. The **reset sequence** puts the
mirror at the reset values. Then it reads every register that has at least one field that isn't
volatile, and compares the value read with the register's reset value outside its volatile fields.
On `regblk` it would read `ID` and `CTRL` and leave `FLAGS` and `COUNT` alone, because every field
in them is volatile. It has to run while the design still holds its reset values, which in the labs
means before anything has written a register.

The **bit-bash sequence** goes through every register, and every bit in it that isn't in a
volatile field, one bit at a time. It writes the register with that bit flipped from the mirror's
value, reads the register back and compares the value read with the mirror. Then it does the same
for that bit a second time, so the bit is written both ways before the sequence moves on to the
next one. It treats a bit with no field as read-only and expects it to read 0, so it checks the
reserved bits too, such as bits 2 to 15 of `FLAGS`.

The model can't send a transfer to an address that has no register, because there's no register
to name, so the router's 246 bad addresses still need raw transfers (Lab 06, Part 4). The model
also knows nothing about what the registers *do* to the rest of the design. The router's `irq`
output depends on `STATUS` and `INT_EN`, and the scoreboard checks it (Lab 06, Part 5).

## Check yourself

1. A testbench has a register model and an adapter, and no predictor. A test writes `0x1` to
   `CTRL` with the model's `write()`, then reads `CTRL` and compares the value with what the mirror
   held before the read. What happens on the golden design?

   <details>
   <summary>Answer</summary>

   The read returns `0x1` and the mirror still holds `0x0`, so the comparison fails although the
   design is right. pyuvm's auto-predict is off unless you turn it on, so not even the model's own
   `write()` updates the mirror. Only `predict()` does, and with no predictor nothing calls it.
   Lab 06, Part 3, step 2 finds the same thing on the router.

   </details>

2. Why would a reset sequence on `regblk` read only `ID` and `CTRL`, and what would a bit bash
   still test in `FLAGS`?

   <details>
   <summary>Answer</summary>

   Every field of `FLAGS` and `COUNT` is volatile, so a read of either register has nothing that
   can be compared with a reset value, and the reset sequence skips them. The bit bash skips the
   bits of volatile fields too, but bits 2 to 15 of `FLAGS` hold no field, so it treats them as
   read-only and checks that they still read 0 after it writes 1 to each.

   </details>

3. A predictor calls `predict(value, kind=UVM_PREDICT_DIRECT)` for every read the bus monitor
   reports. A test reads `CTRL` through the model, and the design returns `0x5` where the mirror
   held `0x1`. What does the mirror hold after the read?

   <details>
   <summary>Answer</summary>

   Still `0x1`. The monitor reports the read while the model's `read()` of `CTRL` is still on the
   bus, and pyuvm skips a `UVM_PREDICT_DIRECT` on a register in that state, with only a warning.
   `UVM_PREDICT_READ` isn't skipped, and under `CTRL`'s `RW` policy it takes the value read, so
   with it the mirror would hold `0x5`.

   </details>

## Further reading

ChipVerify's register-layer pages (section 12) build one SystemVerilog UVM model for one small APB
block, across several pages. pyuvm has the same structure of fields, registers, maps and adapters.
The notes below say where pyuvm 5.0.0 differs, and each "Correction" is something that ChipVerify's
page gets wrong.

- [UVM Register Abstraction Layer](https://www.chipverify.com/uvm/uvm-register-layer): registers,
  fields, maps, and the path of a model write down to the bus.
- [UVM Register Model Classes](https://www.chipverify.com/uvm/uvm-register-model), the clearest
  account of the desired and mirrored values. pyuvm's `uvm_reg` has `set()` and `update()` too,
  but the labs use only the mirror. Correction: its block maps the status register with `"RO"`
  rights, but its write-1-to-clear bit can only be cleared through a map that allows writes.
- [UVM Register Environment](https://www.chipverify.com/uvm/uvm-register-environment): the adapter,
  and the choice between auto-predict and a predictor. In pyuvm, auto-predict is off until you call
  `set_auto_predict(True)`, and the predictor is yours.
- [UVM Register Access Methods](https://www.chipverify.com/uvm/uvm-register-access-methods).
  Correction: it says a front-door `write()` or `read()` always updates the mirror. In
  SystemVerilog UVM that's true only with auto-predict on or a predictor connected, as the same
  page says further down, and the same holds in pyuvm.
- [UVM Register Sequences](https://www.chipverify.com/uvm/uvm-register-sequences): the built-in
  sequences, why the reset test goes before the bit bash, and how to leave a register out. pyuvm
  has none of these sequences.

Next: [Regressions and seeds](regressions-and-seeds.md).
