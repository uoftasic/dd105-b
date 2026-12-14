# The pyuvm register API

Use this page to look things up while you work through
[Lab 06](../labs/lab-06-the-register-block-overview.md). It gives the arguments of each
`configure()` and what `predict()` does under each access policy. It also shows how `read()` and
`write()` reach the bus, what pyuvm reports when something is wrong, and what SystemVerilog UVM has
that pyuvm 5.0.0 doesn't. The router's own register map is in the
[specification](router-spec.md#register-map), with each field's policy and whether the field is
volatile.

Every fact here about pyuvm comes from pyuvm 5.0.0 in the course image or from a run of the six
tests in
[`guide-examples/pyuvm-register-api`](https://github.com/uoftasic/dd105-b/tree/main/guide-examples/pyuvm-register-api).
pyuvm's register layer is in `/usr/local/lib/python3.12/dist-packages/pyuvm/_reg/`, and a reference
like `uvm_reg.py:513` means line 513 of `uvm_reg.py` in that folder. The six tests run on the golden
router, with the reference environment's APB agent, register model and adapter (`labs/ref/tb`) on
the bus side. They print every result on a line that starts with `REGAPI`, and the outputs below are
those lines, as `grep REGAPI` prints them.

## Where pyuvm reports a mistake

pyuvm's register layer doesn't raise an exception for most mistakes. It logs an error or a warning
on a Python logger of its own, `RegModel`, and carries on (`uvm_reg_reporting.py:8-24`). The
tests on this page print each of those records as a line that starts with `REGAPI   RegModel`.
In the labs, `BaseTest` counts every error logged on `RegModel` as well as those of your
components, so an error from the register layer fails the test, and a warning doesn't fail it.

## The classes

You import all of these from `pyuvm`.

| Class | File | What it is |
|---|---|---|
| `uvm_reg_block` | `uvm_reg_block.py` | the register model: it holds the registers and the map |
| `uvm_reg` | `uvm_reg.py` | one register: its fields, and `read()`, `write()`, `mirror()`, `update()` and `predict()` |
| `uvm_reg_field` | `uvm_reg_field.py` | one field: its width, position, access policy, volatility and reset value, and the model's copies of its value |
| `uvm_reg_map` | `uvm_reg_map.py` | the registers by address, and the sequencer and adapter that their operations go through |
| `uvm_reg_adapter` | `uvm_reg_adapter.py` | the base class of your adapter, whose `reg2bus()` and `bus2reg()` you write |
| `uvm_reg_bus_op` | `uvm_reg_item.py` | the operation that the map passes to `reg2bus()` and `bus2reg()` |
| `uvm_reg_predictor` | `uvm_reg_predictor.py` | a class whose constructor raises (see [What pyuvm 5.0.0 lacks](#what-pyuvm-5.0.0-lacks)) |
| `uvm_mem` | `uvm_mem.py` | a memory; the router has none |

The enumerations you pass and get back:

| Enumeration | Values | Where it's used |
|---|---|---|
| `uvm_door_e` | `UVM_FRONTDOOR`, `UVM_BACKDOOR`, `UVM_PREDICT`, `UVM_DEFAULT_DOOR` | the `path` argument of `read()`, `write()`, `mirror()` and `predict()` |
| `uvm_status_e` | `UVM_IS_OK`, `UVM_NOT_OK`, `UVM_HAS_X` | the status that `read()` and `write()` return, and that your `bus2reg()` sets |
| `uvm_check_e` | `UVM_NO_CHECK`, `UVM_CHECK` | the `check` argument of `mirror()` |
| `uvm_access_e` | `UVM_READ`, `UVM_WRITE` | the `kind` of a `uvm_reg_bus_op` |
| `uvm_predict_e` | `UVM_PREDICT_DIRECT`, `UVM_PREDICT_READ`, `UVM_PREDICT_WRITE` | the `kind` argument of `predict()` |
| `uvm_endianness_e` | `UVM_LITTLE_ENDIAN` and four others | the `endian` argument of `create_map()` |

## Configuring a field

A register's `build()` makes each field and configures it (`uvm_reg_field.py:100-195`):

```python
self.NOROUTE = uvm_reg_field("NOROUTE")
self.NOROUTE.configure(self, 1, 0, "W1C", True, 0, True, False, False)
```

| Argument | Meaning |
|---|---|
| `parent` | the register the field belongs to, which is `self` in the register's `build()` |
| `size` | the field's width in bits |
| `lsb_pos` | the position of its lowest bit in the register |
| `access` | the access policy, one of the 26 names under [Access policies](#access-policies); the router's fields use `"RO"`, `"RW"`, `"W1C"` and `"WC"` |
| `volatile` | `True` if the design can change the field on its own |
| `reset` | its value after reset |
| `has_reset` | `True` if the field has a reset value; every router field has one |
| `is_rand` | `True` if the field may be randomized; the course never randomizes a register model, so `False` |
| `individually_accessible` | `True` if a bus transfer can reach the field alone; `False` for the router |

These are the nine arguments of SystemVerilog UVM's `configure()`, in the same order, as DD105-A's
[register layer page](https://uoftasic.com/dd105-a/reference/register-layer.html) lists them.
pyuvm also accepts a call with only the first six, and warns once for each argument you left out:

```text
REGAPI configure() with six arguments: None
REGAPI   DeprecationWarning: The 'has_reset' argument must be specified
REGAPI   DeprecationWarning: The 'is_rand' argument must be specified
REGAPI   DeprecationWarning: The 'individually_accessible' argument must be specified
```

A register keeps its fields sorted by their lowest bit, so the order in which `build()` configures
them doesn't matter. Each time a field is added, the register checks every field against its own
width and against the next field up (`uvm_reg.py:187-222`). `RegPolicyTest` makes six mistakes on
purpose. Four of them log an error on `RegModel`, and none raises:

```text
REGAPI   RegModel ERROR: Access policy 'rw' for field 'blk.LOWER.F' is not a defined field. setting to 'NOACCESS'
REGAPI   RegModel WARNING: Register blk.LOWER is not registered with any map
REGAPI a field configured with "rw": NOACCESS
REGAPI   RegModel ERROR: Access policy 'W1c' for field 'blk.TYPO.F' is not a defined field. setting to 'NOACCESS'
REGAPI   RegModel WARNING: Register blk.TYPO is not registered with any map
REGAPI a field configured with "W1c": NOACCESS
...
REGAPI a 1-bit field with reset value 2: 0
REGAPI a field of size 0: 0
REGAPI   RegModel ERROR: Field F is too large for register WIDE
REGAPI a 40-bit field in a 32-bit register: 40
REGAPI STATUS's fields configured from bit 1 down: the fields in order: ['NOROUTE', 'FULL']
REGAPI   RegModel ERROR: Field A overlaps field B in register OVL
REGAPI two fields over bit 1: OVL
```

- A policy name has to match one of the 26 exactly, capitals included. Any other name, such as
  `"rw"` or `"W1c"`, logs an error and becomes `"NOACCESS"` (`uvm_reg_field.py:160-169`). A
  `NOACCESS` field ignores every predicted write and read. (The warning after each error comes from
  the test asking a register that isn't in a map for its policy.)
- A reset value too wide for its field (`2` in one bit) and a field of size 0 pass without a
  message.
- A field that runs past the register's width, and two fields that share a bit, each log an
  error. The model is built anyway, so a test that used it would go on with a wrong model. In the
  labs, `BaseTest` fails the test for that error. The graders also build your model on its own,
  outside the simulator, before every verdict, and refuse to grade a model that logs an error. You
  run the same build with `make regcheck` in
  [Lab 06, Part 2](../labs/lab-06-the-register-block-overview.md#part-2-the-register-model).

## Configuring a register and adding it to the map

The signatures (`uvm_reg.py:52`, `uvm_reg.py:92`, `uvm_reg_block.py:76`, `uvm_reg_map.py:358`,
`uvm_reg_block.py:179`):

```python
uvm_reg(name, n_bits)
reg.configure(blk_parent, regfile_parent=None, hdl_path="")
reg.build()
reg_map = block.create_map(name, base_addr, n_bytes, endian, byte_addressing=True)
reg_map.add_reg(reg, offset, rights="RW")
block.lock_model()
```

| Call and argument | Meaning |
|---|---|
| `uvm_reg(name, n_bits)` | your register class calls this from its `__init__()`; the width is in bits |
| `reg.configure(blk_parent)` | `blk_parent` is the register block, and the register adds itself to it. The register has no address yet; the map gives it one |
| `reg.build()` | your register's own method, which configures its fields. `configure()` doesn't call it, so the block does, straight after `configure()`, as SystemVerilog UVM's blocks do |
| `create_map(name, base_addr, n_bytes, endian)` | makes the block's map. `base_addr` is added to every register's offset; Lab 06 uses 0. `n_bytes` is the width of the bus in bytes, 4 for the router's 32-bit APB bus. `endian` is `uvm_endianness_e.UVM_LITTLE_ENDIAN` |
| `add_reg(reg, offset, rights)` | puts the register in the map at `offset`, an `int`. `rights` is `"RW"`, `"RO"` or `"WO"`, and says which operations the map lets the model send (see [Rights](#a-maps-rights)) |
| `lock_model()` | finishes the model: the map works out every register's address. A map finds a register by its address (`get_reg_by_offset()`) only once the block is locked |

`RegAddrTest` builds a block whose map starts at `0x20`, with register `A` at offset `0x4` and `B`
at `0x8`, then tries a block that was never locked and one with two registers at one offset:

```text
REGAPI create_map("map", 0x20, 4, UVM_LITTLE_ENDIAN); A at 0x4, B at 0x8 with rights RO
REGAPI A.get_offset(map), A.get_address(map): ('0x4', '0x24')
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_READ, addr 36, data 0x0, n_bits 32, byte_en -1
REGAPI   bus, cycle 8: APB R 24 00000000
REGAPI A.read(...): returned (UVM_IS_OK, 0x0)
...
REGAPI map.get_reg_by_offset(0x28).get_name(): B
REGAPI map.get_reg_by_offset(0x8).get_name(): raised AttributeError: 'NoneType' object has no attribute 'get_name'
REGAPI map.get_reg_by_offset(0xc): None
REGAPI   RegModel ERROR: Cannot get register by offset : block 'unlocked' is not locked
REGAPI map.get_reg_by_offset(0x4) on a block that isn't locked: None
REGAPI   RegModel WARNING: In map 'same_addr_regs.map' register 'same_addr_regs.D' maps to the same address as register 'same_addr_regs.C': 0x4
REGAPI two registers at 0x4: lock_model(), then get_reg_by_offset(0x4).get_name(): C
```

The read of `A` went to address `0x24` on the bus, its offset plus the map's base address, and the
adapter got the address as an `int` (36 is `0x24`). `get_reg_by_offset()` takes that full address
too, and returns `None` for an address that has no register. In a block that isn't locked it returns
`None` for every address and logs an error, so a predictor that looks registers up this way finds
none of them. Two registers at one address log only a warning, and the map finds the first. `make
regcheck` reports a block that isn't locked and two registers at one address
([`labs/common/README.md`](https://github.com/uoftasic/dd105-b/blob/main/labs/common/README.md#the-register-model-first)).

### A map's rights

A register checks its map's `rights` before it sends an operation (`uvm_reg.py:725-743`). A write
through the model to a register added with `"RO"` logs an error and returns `UVM_NOT_OK`, and
nothing reaches the bus:

```text
REGAPI   RegModel ERROR: Cannot write read-only register 'addr_regs.B'
REGAPI B.write(0x1, ...): returned UVM_NOT_OK
```

`rights` also limits each field's policy as the map sees it: under `"RO"` rights a `RW` or `W1C`
field acts as `RO` (`uvm_reg_field.py:246-308`). The router's `ID` and `LEVEL` are read-only, but
the router takes a write to them without an error, and Lab 06's bit bash writes them to check
that. So Lab 06 adds every register with `"RW"` and lets each field's policy say what a write does.
A name other than `"RW"`, `"RO"` and `"WO"` isn't refused when you add the register. Each later
look at a field's policy through that map logs a warning and gets `NOACCESS`:

```text
REGAPI add_reg(reg, 0x0, "XX"): None
REGAPI   RegModel WARNING: Register 'xblk.R' containing field 'F' is mapped in map 'xblk.m' with unknown access rights 'XX'
REGAPI   RegModel WARNING: Register 'xblk.R' containing field 'F' is mapped in map 'xblk.m' with unknown access rights 'XX'
REGAPI   then F.get_access(map): NOACCESS
```

## Access policies

pyuvm accepts 26 policy names (`uvm_reg_field.py:40-72`). `predict()` with `UVM_PREDICT_WRITE`
applies the policy's write rule (`_predict()`, `uvm_reg_field.py:669-702`), and with
`UVM_PREDICT_READ` its read rule (`uvm_reg_field.py:751-767`). `RegPolicyTest` gives a 4-bit field
each policy in turn, with a reset value of `0x5`. Before each prediction it puts the mirror at
`0xc` with `UVM_PREDICT_DIRECT`. In the table, then, `0xc` means that the mirror didn't change,
`0xa` that it took the value written, and `0x3` that it took the value read:

```text
REGAPI   policy    WRITE of 0xa    READ of 0x3
REGAPI   RO          0xc             0x3
REGAPI   RW          0xa             0x3
REGAPI   RC          0xc             0x0
REGAPI   RS          0xc             0xf
REGAPI   WRC         0xa             0x0
REGAPI   WRS         0xa             0xf
REGAPI   WC          0x0             0x3
REGAPI   WS          0xf             0x3
REGAPI   WSRC        0xf             0x0
REGAPI   WCRS        0x0             0xf
REGAPI   W1C         0x4             0x3
REGAPI   W1S         0xe             0x3
REGAPI   W1T         0x6             0x3
REGAPI   W0C         0x8             0x3
REGAPI   W0S         0xd             0x3
REGAPI   W0T         0x9             0x3
REGAPI   W1SRC       0xe             0x0
REGAPI   W1CRS       0x4             0xf
REGAPI   W0SRC       0xd             0x0
REGAPI   W0CRS       0x8             0xf
REGAPI   WO          0xa             0xc
REGAPI   WOC         0x0             0xc
REGAPI   WOS         0xf             0xc
REGAPI   W1          0xa             0x3
REGAPI   WO1         0xa             0xc
REGAPI   NOACCESS    0xc             0xc
```

The router's four policies behave like this:

| Policy | Router fields | A predicted write | A predicted read |
|---|---|---|---|
| `RO` | `ID`, `LEVEL0`, `LEVEL1` | leaves the mirror as it was | takes the value read |
| `RW` | `CTRL.EN`, `INT_EN`'s three, `ROUTEn.EN` and `ROUTEn.PORT` | takes the value written | takes the value read |
| `W1C` | `STATUS`'s three | clears the bits written as 1 (`0xc` and `0xa` give `0x4`) | takes the value read |
| `WC` | `NOROUTE_CNT`, `FULL_CNT` | clears every bit | takes the value read |

Every row matches what SystemVerilog UVM's `uvm_reg_field::do_predict()` does, which we read in
[`uvm_reg_field.svh`](https://github.com/uoftasic/dd105-a/blob/main/third_party/uvm/src/reg/uvm_reg_field.svh)
in DD105-A's copy of the library, UVM 2020-3.2. A read that clears or sets the field (`RC`, `RS` and
the policies ending in `RC` or `RS`) gives 0 or all ones; a write-only field (`WO`, `WOC`, `WOS`,
`WO1`) and a `NOACCESS` field keep their mirror; every other field takes the value read. `W1` takes
the first value written after a hard reset and keeps it.

## predict()

```python
reg.predict(value, be=-1, kind=uvm_predict_e.UVM_PREDICT_DIRECT,
            path=uvm_door_e.UVM_FRONTDOOR, map=None, fname="", lineno=0)
```

A register's `predict()` (`uvm_reg.py:657-674`) hands each field its own bits of `value` through
the field's `do_predict()` (`uvm_reg.py:860-881`). The field works out the predicted value from
`kind`, `path` and its policy, and sets both its mirror and its desired value to it
(`uvm_reg_field.py:723-777`). `predict()` returns `True` unless the operation's status is
`UVM_NOT_OK`.

Pass `kind` and `path` by name. `kind` is the third parameter, after `be`, the byte enables, so
`predict(value, kind)` passes the kind as `be`, and the register raises `TypeError` before any
field's mirror has changed. A `path` other than `UVM_FRONTDOOR` or `UVM_PREDICT` skips the policy,
and the field takes the value as it is, as SystemVerilog UVM does for a back-door write.
`RegPolicyTest` predicts a write on `STATUS` each of the three ways:

```text
REGAPI STATUS at 0x7, then predict(0x1, kind=UVM_PREDICT_WRITE): 0x6
REGAPI STATUS at 0x7, then predict(0x1, kind=UVM_PREDICT_WRITE, path=uvm_door_e.UVM_BACKDOOR): 0x1
REGAPI STATUS at 0x7, then predict(0x1, UVM_PREDICT_WRITE): raised TypeError: unsupported operand type(s) for >>: 'uvm_predict_e' and 'int'
REGAPI   STATUS's mirror after that: 0x7
```

### A prediction during the register's own operation

From the moment a `read()` or `write()` on a register hands its operation to the map until the
transfer has finished, the register is busy (`uvm_reg.py:794-813`, `uvm_reg.py:838-858`). A
`UVM_PREDICT_DIRECT` on a busy register is skipped: the register logs a warning on `RegModel` and
leaves every field as it was (`uvm_reg.py:867-872`). `predict()` still returns `True`, and a
warning doesn't fail a lab test, so nothing tells your test that the mirror missed the value. A
`UVM_PREDICT_WRITE` or `UVM_PREDICT_READ` goes through. `RegTwoOpsTest` predicts on `CTRL` one
cycle into a model write of `CTRL`:

```text
REGAPI   RegModel WARNING: Trying to predict value of register 'CTRL' while it is being accessed
REGAPI CTRL.predict(0x0, kind=UVM_PREDICT_DIRECT), one cycle into that write: True
REGAPI CTRL.predict(0x0, kind=UVM_PREDICT_WRITE), in the same cycle: True
```

A predictor on the bus monitor sees the model's own transfers while the register is still busy,
because the monitor reports a transfer before the driver has finished it. So Lab 06's predictor uses
`UVM_PREDICT_WRITE` for a write and `UVM_PREDICT_READ` for a read, never `UVM_PREDICT_DIRECT`. [Part
3, step 1](../labs/lab-06-the-register-block-overview.md#part-3-the-predictor-and-the-bit-bash)
shows the difference on your own model, with `make predict`.

### The model's other values

| Method | What it does |
|---|---|
| `reg.get_mirrored_value()` | the mirror: every field's mirror, shifted into its place (`uvm_reg.py:423-429`). A field's own `get_mirrored_value()` logs a warning on `RegModel` each time it is called on a volatile field (`uvm_reg_field.py:387-397`), so this logs one for each volatile field of the register |
| `reg.set(value)`, `reg.get()` | the desired value, the value you want the register to have. `set()` applies each field's write rule to it |
| `reg.needs_update()` | `True` if the desired value differs from the mirror in any field |
| `reg.reset(kind="HARD")`, `block.reset(kind="HARD")` | every field's mirror and desired value back to its reset value. The register's `reset()` also releases the lock that its `read()` and `write()` hold (see [One operation per register at a time](#one-operation-per-register-at-a-time)) |
| `reg_map.reset(kind="SOFT")` | resets every register in the map, with `"SOFT"` unless you pass `"HARD"`. The router's fields have only a `"HARD"` reset value, and a field leaves its mirror alone for a kind it has no value for |
| `reg.get_reset()`, `field.get_reset()` | the reset value |
| `field.get_access(map)`, `field.is_volatile()`, `field.get_lsb_pos()`, `field.get_n_bits()` | what `configure()` was given, except that `get_access()` gives the policy as the map's rights limit it |
| `reg.get_fields()`, `reg.get_n_bits()`, `reg.get_offset(map)`, `reg.get_address(map)` | the register's fields from bit 0 up; its width; its offset in the map, and that plus the map's base address. `get_reg_size()` still works, and warns that `get_n_bits()` replaces it |

The warning from `get_mirrored_value()` on `STATUS`, all three of whose fields are volatile:

```text
REGAPI   RegModel WARNING: Mirrored value returned for volatile field 'router_regs.STATUS.NOROUTE', register 'router_regs.STATUS' may not reflect the actual current value.
REGAPI   RegModel WARNING: Mirrored value returned for volatile field 'router_regs.STATUS.FULL', register 'router_regs.STATUS' may not reflect the actual current value.
REGAPI   RegModel WARNING: Mirrored value returned for volatile field 'router_regs.STATUS.OVERSIZE', register 'router_regs.STATUS' may not reflect the actual current value.
REGAPI STATUS.get_mirrored_value(): 0x7
```

A check that compares a read with the mirror only in the fields that aren't volatile doesn't need
the volatile fields' mirrors at all. Lab 06's `router_ral.py` has a helper, `mirrored(reg)`, that
adds up the mirrors of the fields that aren't volatile, so its checks log no warnings.

## read(), write(), mirror() and update()

```python
status = await reg.write(value, path=uvm_door_e.UVM_DEFAULT_DOOR, map=None)
status, value = await reg.read(path=uvm_door_e.UVM_DEFAULT_DOOR, map=None)
status = await reg.mirror(check=uvm_check_e.UVM_NO_CHECK, path=uvm_door_e.UVM_DEFAULT_DOOR, map=None)
status = await reg.update(path=uvm_door_e.UVM_DEFAULT_DOOR, map=None)
```

Each returns a `uvm_status_e`, and `read()` also returns the value read (`uvm_reg.py:469-655`).
After these arguments, each takes the same optional ones as the SystemVerilog UVM method, starting
with `parent`, the sequence the operation belongs to.

| Argument | Meaning |
|---|---|
| `value` | the value to write. Bits above the register's width are dropped, and bits with no field aren't: they go to the bus as they are |
| `path` | `uvm_door_e.UVM_FRONTDOOR`, the bus. `UVM_DEFAULT_DOOR` means the block's default door, which is the front door unless you change it. `UVM_BACKDOOR` raises `NotImplementedError`, and `UVM_PREDICT` returns `UVM_NOT_OK` with nothing on the bus |
| `map` | the map that holds the register; Lab 06's is `regs.map`. `None` means the block's default map, which in Lab 06 is the only one |
| `check` | `mirror()` only: `UVM_CHECK` compares the value read with the mirror |

pyuvm 4 took the map first, `read(map, path, check)`. pyuvm 5 still accepts a call with the map
first, and warns with a `DeprecationWarning`.

For a front-door operation, the map builds a `uvm_reg_bus_op` and hands it to your adapter's
`reg2bus()`. It starts the item that `reg2bus()` returns on the map's sequencer, waits for the
driver to finish it, calls `bus2reg(item, rw)`, and returns the status that `bus2reg()` put in
`rw.status`, with `rw.data` for a read (`uvm_reg_map.py:955-989`). Unless auto-predict is on, the
map doesn't change the mirror. `RegOpsTest` reads and writes registers through the map, on the
golden router:

```text
REGAPI ID's mirror before the read: 0xd1050001
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_READ, addr 0, data 0x0, n_bits 32, byte_en -1
REGAPI   bus, cycle 8: APB R 00 d1050001
REGAPI ID.read(uvm_door_e.UVM_FRONTDOOR, map): returned (UVM_IS_OK, 0xd1050001)
REGAPI ID's mirror after the read: 0xd1050001
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_WRITE, addr 4, data 0x1, n_bits 32, byte_en -1
REGAPI   bus, cycle 11: APB W 04 00000001
REGAPI CTRL.write(0x1, uvm_door_e.UVM_FRONTDOOR, map): returned UVM_IS_OK
REGAPI CTRL's mirror after the write: 0x0
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_READ, addr 4, data 0x0, n_bits 32, byte_en -1
REGAPI   bus, cycle 14: APB R 04 00000001
REGAPI CTRL.read(map, uvm_door_e.UVM_FRONTDOOR), pyuvm 4's order: returned (UVM_IS_OK, 0x1)
REGAPI   DeprecationWarning: The 'read' arguments has changed in order to match IEEE 1800.2 standard.
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_READ, addr 4, data 0x0, n_bits 32, byte_en -1
REGAPI   bus, cycle 18: APB R 04 00000001
REGAPI CTRL.read(): returned (UVM_IS_OK, 0x1)
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_READ, addr 4, data 0x0, n_bits 32, byte_en -1
REGAPI   bus, cycle 22: APB R 04 00000001
REGAPI   RegModel ERROR: Register 'router_regs.CTRL' value read from DUT (0x1) does not match mirrored value (0x0)
REGAPI CTRL.mirror(uvm_check_e.UVM_CHECK, uvm_door_e.UVM_FRONTDOOR, map): returned UVM_IS_OK
REGAPI CTRL's mirror after mirror(): 0x1
REGAPI INT_EN.set(0x5): get() is 0x5, get_mirrored_value() is 0x0, needs_update() is True
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_WRITE, addr 12, data 0x5, n_bits 32, byte_en -1
REGAPI   bus, cycle 26: APB W 0c 00000005
REGAPI INT_EN.update(): returned UVM_IS_OK
REGAPI   transfers on the bus during that update: 1; INT_EN's mirror after it: 0x0
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_WRITE, addr 32, data 0x1ff, n_bits 32, byte_en -1
REGAPI   bus, cycle 28: APB W 20 000001ff
REGAPI ROUTE0.write(0x1ff, ...), a value wider than ROUTE0's fields: returned UVM_IS_OK
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_READ, addr 32, data 0x0, n_bits 32, byte_en -1
REGAPI   bus, cycle 33: APB R 20 00000003
REGAPI ROUTE0.read(...): returned (UVM_IS_OK, 0x3)
...
```

`ID`'s mirror is already `0xd1050001` before the read, because the test's environment calls
`regs.reset("HARD")` when it builds the model. `CTRL`'s mirror stays at `0x0` after the write of
`0x1` and after both reads: with auto-predict off, `read()` and `write()` leave the mirror alone.
`mirror()` does change it, because it predicts the value it read itself (`uvm_reg.py:622-655`).
With `UVM_CHECK` it first compares the value read with the mirror and logs an error on `RegModel`
if they differ. It compares only the bits of fields that aren't volatile (`uvm_reg.py:749-767`).
SystemVerilog UVM's `do_check()` compares the bits with no field too, which on the router must
read 0, so Lab 06's own `check_reg()` compares those bits as well. `update()` wrote `INT_EN`'s
desired value, `0x5`, in one transfer, and left the mirror at `0x0` too. The write of `0x1ff` to
`ROUTE0` put all nine bits on the bus, although `ROUTE0` has fields only at bits 0 and 1.

### One operation per register at a time

Each register holds a cocotb `Lock` for the whole of a `read()`, `write()`, `peek()` or `poke()`
(`uvm_reg.py:68`, `496`, `538`, `553`, `578`), so an operation that starts while another is
under way on the same register waits for it, as in SystemVerilog UVM. Operations on two different
registers can overlap. `RegTwoOpsTest` overlaps two operations on `CTRL` twice, and then an
operation on `CTRL` with one on `INT_EN`:

```text
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_WRITE, addr 4, data 0x1, n_bits 32, byte_en -1
REGAPI   bus, cycle 6: APB W 04 00000001
REGAPI CTRL.write(0x1, ...), started first: returned UVM_IS_OK
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_WRITE, addr 4, data 0x0, n_bits 32, byte_en -1
REGAPI   bus, cycle 8: APB W 04 00000000
REGAPI CTRL.write(0x0, ...), started in the same time step: returned UVM_IS_OK
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_WRITE, addr 4, data 0x1, n_bits 32, byte_en -1
REGAPI   bus, cycle 11: APB W 04 00000001
REGAPI CTRL.write(0x1, ...): returned UVM_IS_OK
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_READ, addr 4, data 0x0, n_bits 32, byte_en -1
REGAPI   bus, cycle 15: APB R 04 00000001
REGAPI CTRL.read(...), one cycle into that write: returned (UVM_IS_OK, 0x1)
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_WRITE, addr 4, data 0x0, n_bits 32, byte_en -1
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_WRITE, addr 12, data 0x7, n_bits 32, byte_en -1
REGAPI   bus, cycle 19: APB W 04 00000000
REGAPI CTRL.write(0x0, ...): returned UVM_IS_OK
REGAPI   bus, cycle 21: APB W 0c 00000007
REGAPI INT_EN.write(0x7, ...), started in the same time step: returned UVM_IS_OK
```

In each pair on `CTRL`, the second operation's `reg2bus()` comes only after the first operation's
transfer has finished. `CTRL` and `INT_EN` both reach `reg2bus()` without waiting for each other,
and their transfers go through the APB sequencer one after the other.

A register's `reset()` releases its lock if the lock is held (`uvm_reg.py:437-449`). SystemVerilog
UVM's `reset()` does the same, but there the operation that held the lock is killed with the reset.
In pyuvm it goes on, and when it ends it releases the lock a second time and raises
`RuntimeError: Attempt to release an unacquired Lock`. The router can be reset in the middle of a
transfer, so Lab 06's predictor and reset sequence reset the mirror field by field, with a helper,
`reset_mirror(regs)`, that calls each field's `reset()` and leaves the registers' locks alone.

## Your adapter

Your adapter derives from `uvm_reg_adapter`, whose `reg2bus()` and `bus2reg()` do nothing until you
override them (`uvm_reg_adapter.py:35-39`). A `reg2bus()` that returns `None` makes the map raise
`UVMFatalError` (`uvm_reg_map.py:968-971`).

| Method | The map calls it | Yours does |
|---|---|---|
| `reg2bus(rw)` | with each front-door operation, before anything reaches the bus | returns a new bus item (an `ApbItem` in Lab 06) made from `rw` |
| `bus2reg(item, rw)` | with the same item, once the driver has finished it | sets `rw.kind`, `rw.data` and `rw.status` from the item; `rw.status` is what `read()` or `write()` returns |

`rw` is a `uvm_reg_bus_op` (`uvm_reg_item.py:154-160`):

| Field | In `reg2bus()` |
|---|---|
| `kind` | `uvm_access_e.UVM_READ` or `uvm_access_e.UVM_WRITE` |
| `addr` | the register's address on the bus, an `int`: its offset plus the map's base address |
| `data` | the value to write, or 0 for a read |
| `n_bits` | the register's width, or the bus's if that is narrower |
| `byte_en` | the byte enables. The map fills them in only if the adapter's `supports_byte_enable` is `True`, which it isn't unless you set it; otherwise they arrive as `-1` |
| `status` | for `bus2reg()` to set: `uvm_status_e.UVM_IS_OK`, or `UVM_NOT_OK` for a transfer that failed (on the router, one that ended with `PSLVERR`) |

The environment gives the map its sequencer and adapter in one call,
`regs.map.set_sequencer(sequencer, adapter)` (`uvm_reg_map.py:503-517`). `set_adapter()` still
exists and warns that it's deprecated. A map with no sequencer or no adapter raises on the first
operation:

```text
REGAPI E.write(0x1, ...) through a map with no sequencer: raised UVMFatalError: Register map 'nomap_blk.map' has no adapter configured for frontdoor access to 'nomap_blk.E'. Call set_sequencer(sequencer, adapter) before using register frontdoor reads or writes.
```

## Auto-predict and check-on-read

A map has two switches, both off when the map is made (`uvm_reg_map.py:258-259`, `867-879`):

- `set_auto_predict(True)`: after each operation that the model sends and that ends with
  `UVM_IS_OK`, the register predicts it itself, a write with `UVM_PREDICT_WRITE` and a read with
  `UVM_PREDICT_READ` (`uvm_reg.py:807-813`, `853-858`).
- `set_check_on_read(True)`: with auto-predict on, each read through the model is compared with the
  mirror first, as `mirror(UVM_CHECK)` does, and a difference logs an error on `RegModel`.

`RegAutoPredictTest` turns both on:

```text
REGAPI map.get_auto_predict(): False, map.get_check_on_read(): False
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_WRITE, addr 4, data 0x1, n_bits 32, byte_en -1
REGAPI   bus, cycle 5: APB W 04 00000001
REGAPI with map.set_auto_predict(True): CTRL.write(0x1, ...): returned UVM_IS_OK
REGAPI   CTRL's mirror after it: 0x1
...
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_READ, addr 12, data 0x0, n_bits 32, byte_en -1
REGAPI   bus, cycle 14: APB R 0c 00000000
REGAPI   RegModel ERROR: Register 'router_regs.INT_EN' value read from DUT (0x0) does not match mirrored value (0x3)
REGAPI with map.set_check_on_read(True) too, INT_EN at 0, its mirror put at 0x3: INT_EN.read(...): returned (UVM_IS_OK, 0x0)
REGAPI   INT_EN's mirror after it: 0x0
REGAPI   RegModel WARNING: Mirrored value returned for volatile field 'router_regs.LEVEL.LEVEL0', register 'router_regs.LEVEL' may not reflect the actual current value.
REGAPI   RegModel WARNING: Mirrored value returned for volatile field 'router_regs.LEVEL.LEVEL1', register 'router_regs.LEVEL' may not reflect the actual current value.
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_READ, addr 20, data 0x0, n_bits 32, byte_en -1
REGAPI   bus, cycle 19: APB R 14 00000000
REGAPI the same, LEVEL (every field volatile) put at 0x1: LEVEL.read(...): returned (UVM_IS_OK, 0x0)
```

Auto-predict sees only the operations that the model sends. A raw APB sequence, such as Lab 05's
`wr()` and the bad-address checks of Lab 06, Part 4, goes around the model, so the mirror misses
it. That's why Lab 06 leaves both switches off and has you write a predictor on the APB monitor,
which sees every transfer, whoever started it. Your predictor does the comparing too, and checks
the reserved bits that `do_check()` leaves out.

## What pyuvm 5.0.0 lacks

The first column of this table is SystemVerilog UVM's register layer as DD105-A's
[register layer page](https://uoftasic.com/dd105-a/reference/register-layer.html) describes it,
and the second is what pyuvm 5.0.0 has in its place.

| SystemVerilog UVM | pyuvm 5.0.0 | Shown by |
|---|---|---|
| `uvm_reg_predictor`, which updates the mirror from a bus monitor's transfers | a class whose constructor can't finish: its first line raises `TypeError` in the course image, and its last line is `raise NotImplementedError` | `uvm_reg_predictor.py:24-31`; `RegPolicyTest` |
| `uvm_reg_hw_reset_seq`, `uvm_reg_bit_bash_seq`, `uvm_reg_access_seq`, `uvm_reg_mem_built_in_seq` | none of them. pyuvm has their base class, `uvm_reg_sequence`, and `uvm_reg_frontdoor` | `RegPolicyTest` |
| the back door: `read()` and `write()` with `UVM_BACKDOOR`, `peek()` and `poke()` | each raises `NotImplementedError`. `add_hdl_path()` on a block stores the path, and nothing reads it | `RegBackdoorTest`; `uvm_reg.py:712`, `789-792` |
| `reset()` in the middle of an operation kills the operation | the operation goes on and raises `RuntimeError` when it ends | [above](#one-operation-per-register-at-a-time) |

So in Lab 06 you write a predictor, a reset sequence and a bit-bash sequence. What `RegPolicyTest`
found:

```text
REGAPI uvm_reg_predictor("predictor", self): raised TypeError: uvm_port_base.__init__() missing 1 required positional argument: 'parent'
REGAPI uvm_reg has read, write, predict, get_mirrored_value, set, get, reset, mirror, update, needs_update, peek, poke, get_reset, get_n_bits, get_reg_size; it has no -
REGAPI uvm_reg_field has predict, get_mirrored_value, get_reset, get, set, reset, is_volatile, get_access; it has no -
REGAPI uvm_reg_map has set_sequencer, set_adapter, reset, get_registers, get_reg_by_offset, set_auto_predict, set_check_on_read; it has no set_predictor
REGAPI uvm_reg_block has create_map, lock_model, get_registers, get_reg_by_name, mirror, update, reset; it has no -
REGAPI in pyuvm: uvm_reg_predictor, uvm_reg_sequence, uvm_reg_frontdoor; not in pyuvm: uvm_reg_hw_reset_seq, uvm_reg_bit_bash_seq, uvm_reg_access_seq, uvm_reg_mem_built_in_seq
```

The back door, in `RegBackdoorTest`:

```text
REGAPI CTRL.read(uvm_door_e.UVM_BACKDOOR, map): raised NotImplementedError: 
REGAPI   reg2bus() got a uvm_reg_bus_op: kind UVM_READ, addr 4, data 0x0, n_bits 32, byte_en -1
REGAPI   bus, cycle 7: APB R 04 00000000
REGAPI CTRL.read(uvm_door_e.UVM_FRONTDOOR, map) after that: returned (UVM_IS_OK, 0x0)
REGAPI INT_EN.write(0x1, uvm_door_e.UVM_BACKDOOR, map): raised NotImplementedError: 
REGAPI ROUTE0.read(uvm_door_e.UVM_PREDICT, map): returned (UVM_NOT_OK, 0x0)
REGAPI CTRL.peek(): raised NotImplementedError: 
REGAPI CTRL.poke(0x1): raised NotImplementedError: 
REGAPI transfers on the bus: 1
```

The front-door read of `CTRL` after the failed back-door read went through: the exception released
the register's lock on its way out.
