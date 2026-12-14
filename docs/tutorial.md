# Tutorial: AWI-ESM3 output to CMIP7

This walks through the AWI-ESM3 example in `examples/awiesm3/` with synthetic data: a run file,
rules, a model step, and the two commands `diagnose` and `cmorize`.

To go through the same example one cell at a time, with each step and its checks shown in turn,
open the notebook `examples/awiesm3/tutorial.ipynb` (from the repository root):

```sh
uv run --with jupyterlab jupyter lab examples/awiesm3/tutorial.ipynb
```

## Setup

```sh
uv sync
uv run esgvoc use cmip7@2.5.11          # the pinned CMIP7 vocabulary database, once
uv run python examples/awiesm3/make_demo_input.py
cd examples/awiesm3
```

`make_demo_input.py` writes yearly files for 2000–2001 into `demo/outdata/`, named and shaped as
XIOS writes them (`atm_remapped_1m_tisr_1m_2000-2000.nc`, with `time_counter`, `time_centered`
and XIOS global attributes). The values are random. `tisr` is written without a units attribute
on purpose.

## What is in the example

```
examples/awiesm3/
  run.toml            what all rules of the run share
  steps.toml          shared step lists (fragments) the rules include
  rules/tas.toml      one output variable each
  rules/rsut.toml
  rules/ta.toml
  rules/tas_from_daily.toml
  awiesm3/steps.py    model step xios_time
  awiesm3/units.py    units of XIOS variables that come without them
```

**The run file** holds what is the same for every rule: who made the data, how the model wrote
it, and where files are.

```toml
[identity]
activity_id = "CMIP"
institution_id = "AWI"
source_id = "AWI-ESM3-5-2-cc-LR"
experiment_id = "piControl"
variant_label = "r1i1p1f1"
nominal_resolution = "100 km"
license_id = "CC-BY-4.0"

[rules]
fragments = "steps.toml"

[model]
accumulation_period = "1 hour"   # LR: TSTEP=3600, output every step

[input]
directory = "demo/outdata"
units = "awiesm3.units:XIOS"

[output]
root = "demo/cmorized"
```

An optional `[compute]` table sets what `diagnose`'s memory bound assumes: `threads = 4`
(Dask's default when unset), `workers = 8` for a distributed cluster (the bound is then per
worker, with `threads` per worker), and `memory_budget = "8 GB"`, above which it warns. Run
under an active `dask.distributed` client, the bound takes workers and threads from it, and
the workers' memory limit as the budget.

**A rule** is one output variable: its CMIP7 compound name, its named inputs with the units
expected of them, the grid, and the steps in order.

```toml
[rule]
name = "rsut"
compound_name = "atmos.rsut.tavg-u-hxy-u.mon.glb"

[inputs.tisr]
units = "J m-2"
pattern = 'atm_remapped_1m_tisr_1m_\d{4}-\d{4}\.nc$'

[inputs.tsr]
units = "J m-2"
pattern = 'atm_remapped_1m_tsr_1m_\d{4}-\d{4}\.nc$'

[grid]
label = "g271"

[[steps]]
step = "linear_combination"
terms = [{ input = "tisr", factor = 1 }, { input = "tsr", factor = -1 }]
[[steps]]
step = "awiesm3.steps:xios_time"
[[steps]]
step = "deaccumulate"
[[steps]]
step = "convert_units"
[[steps]]
use = "finish"
```

Everything else about the output (units, standard name, cell methods, dimensions, the 19
pressure levels of `ta`) comes from the CMIP7 tables by the compound name. The rule doesn't
repeat it.

`use = "finish"` includes the fragment `finish` from `steps.toml` at that point: time and
spatial bounds, scalar coordinates, coordinate and variable attributes, the same for all four
rules. A fragment is used as it is. Anything that differs per rule (the terms above, the
pressure levels of `ta`) stays in the rule, and a rule that needs a different ending writes its
steps out. In the step record and the file's `history`, steps from a fragment carry its name
(`5 set_time_bounds (finish)`).

`awiesm3.steps:xios_time` is a model step: an ordinary function in an ordinary module, named
`module:function`. The command puts the run file's directory on the Python path, so modules next
to it are found.

## Diagnose before writing

```sh
uv run toypycmor diagnose run.toml rules/rsut.toml
```

```
rule rsut -> atmos.rsut.tavg-u-hxy-u.mon.glb
  rule       ok
    note: assumed of the input: coordinate_values_in_range, coordinates_monotonic, frequency_matches, input_units_match, inputs_present
  vocabulary ok
  inputs     ok
    note: input_units_match: 'tisr' had no units; 'J m-2' from awiesm3.units:XIOS
    tisr
      2 file(s): atm_remapped_1m_tisr_1m_2000-2000.nc .. atm_remapped_1m_tisr_1m_2001-2001.nc
      tisr(time_counter=24, lat=8, lon=16) float32
      units: J m-2 (from awiesm3.units:XIOS); the rule expects 'J m-2'
      time_counter: 2000-01-16 .. 2001-12-16, mon, gregorian
    tsr
      ...
  run        ok
    note: memory: up to 108.00 kiB at peak with 8 threads; each of 2 output chunks (up to 6.00 kiB) needs 2 input chunks (12.00 kiB), counted 4 times for reading, decoding and computing
    steps that ran:
      1 linear_combination: +output_present, units_known  [2 ms]
      2 xios_time: +dimensions_correct  [6 ms]
      3 deaccumulate: +-  [1 ms]
      4 convert_units: +units_correct  [0 ms]
      5 set_time_bounds (finish): +bounds_shape_valid, bounds_values_consistent, time_bounds_present, time_midpoint_correct  [1 ms]
      6 set_time_midpoint (finish): +- (changed nothing)  [1 ms]
      ...
  not checked: the written file (diagnose writes nothing)
```

Four stages:

- **rule**: the step list works on paper. Every check a step requires must be true by then,
  either provided by an earlier step or assumed of the input. "Assumed of the input" lists
  what the raw data must already satisfy because no step provides it. A step placed after the
  `set_*` steps gets an `advice:` note here (see below).
- **vocabulary**: the identity, grid label and compound name against the CMIP7 vocabularies
  (esgvoc).
- **inputs**: each named input on its own (files, variable, units, years, gaps), what it looks
  like, then the merge. `tisr` has no units in the file; the model's units table supplied them,
  and the note says so.
- **run**: the steps on the lazy data. After every step, the checks it provides must pass and
  nothing that was true may turn false unless the step says it invalidates it. The `+` list is
  what became true at that step. `(changed nothing)` marks a step that left the dataset exactly as
  it was; for a step of the rule itself (not from a fragment) the run stage adds a note asking
  whether it is needed. If the run stops, `diagnose` tries each later step once in front of the
  failing one and adds a `fix:` note for each move that makes the run pass. After a good run
  the `memory:` note is an upper bound for the write's peak, from the lazy graph only: each
  output chunk traced back to the input chunks it needs (here one file per year and input),
  counted 4 times (reading, decoding, computing), times the threads that work at once. Dask
  usually stays well below it; it is for saying "this won't fit". Daily input for a monthly variable is chunked by month, not by
  file, so each monthly output reads only its own month; with one chunk per year, the
  workers of a distributed cluster would each copy whole years.

Nothing is computed beyond what the checks need, and nothing is written.

## What a problem looks like

Take away one year of `tsr` and diagnose again:

```
  inputs     failed
    input (tisr, tsr): inputs tisr, tsr don't share their coordinates: time_counter: tisr 24 values, 2000-01-16 .. 2001-12-16; tsr 12 values, 2000-01-16 .. 2000-12-16
  ...
  run        skipped
    note: skipped: the inputs didn't open
```

The inputs are not cut to their common part. Other problems are named the same way:

| Problem | Reported as |
|---|---|
| a month missing in the files | `input 'tsr': missing 2000-07` |
| a file in °C under a rule expecting K | `'2t' says units='degC', but the rule expects 'K'` |
| no units in the file and none in the units table | `'tisr' has no units attribute; ... add it to the model's units table` |
| `deaccumulate` left out | `[4 convert_units] ... can't convert 'J m-2' to 'W m-2'` |
| no accumulation period anywhere | `period: no accumulation period: set [model] accumulation_period in the run file` |
| `experiment_id = "picontrol"` | `'picontrol' is not a CMIP7 experiment term; did you mean 'piControl'?` |
| a step name typo | `no step 'set_time_bound'; did you mean 'set_time_bounds'?` |
| `xios_time` before `linear_combination` | `[1 xios_time] dimensions_correct (rsut): ... no output variable yet`, and `fix: moving step 2 linear_combination before step 1 xios_time makes the run pass` |
| `convert_units` moved to the end | runs as written, with `advice: [10 convert_units] order ...: runs after the describing step 4 set_time_bounds (finish) ...` |
| a model step that subtracts the time mean | `memory: ... needs all 4 input chunks ...`: every output chunk waits for all of time |
| an estimate above `[compute] memory_budget` | `warning: memory: ...; over the memory budget of 8.00 GiB` |
| `convert_units` in `tas`, whose input is already in K | `3 convert_units changed nothing on this input; is it needed?` |

`diagnose` reports every stage it can reach in one go. A broken step list and a missing month
show up together.

## Write

```sh
uv run toypycmor cmorize run.toml rules
```

```
rules tas, tas_from_daily all write atmos.tas.tavg-h2m-hxy-u.mon.glb; pick one
```

The example has two ways to make monthly `tas`: from monthly input, and as a mean of daily
input. They would write the same file, so the run is refused before anything is read. Pick one:

```sh
uv run toypycmor cmorize run.toml rules/tas.toml rules/rsut.toml rules/ta.toml
```

```
tas: demo/cmorized/MIP-DRS7/CMIP7/CMIP/AWI/AWI-ESM3-5-2-cc-LR/piControl/r1i1p1f1/glb/mon/tas/tavg-h2m-hxy-u/g271/v20261214/tas_tavg-h2m-hxy-u_mon_glb_g271_AWI-ESM3-5-2-cc-LR_piControl_r1i1p1f1_200001-200112.nc
rsut: demo/cmorized/.../rsut_tavg-u-hxy-u_mon_glb_g271_AWI-ESM3-5-2-cc-LR_piControl_r1i1p1f1_200001-200112.nc
ta: demo/cmorized/.../ta_tavg-p19-hxy-air_mon_glb_g271_AWI-ESM3-5-2-cc-LR_piControl_r1i1p1f1_200001-200112.nc
```

Directory and file names come from esgvoc's CMIP7 DRS. Each file is written to a hidden
temporary name, opened again, and checked: every output check plus the global attributes
against esgvoc. Only then is it renamed into place. An existing file is not replaced unless
`--overwrite` is given.

In the written `rsut`, the units are `W m-2`, the calendar is the input's `gregorian`, each
file has its own `tracking_id`, and `history` lists the steps that ran.

## From Python

The same, step by step:

```python
from toypycmor.rules import load_rule, load_run
from toypycmor.diagnose import diagnose
from toypycmor.cmorize import cmorize

run = load_run("run.toml")
rule = load_rule("rules/rsut.toml", run.fragments)
print(diagnose(rule, run))
written = cmorize(rule, run)
```

Or the pieces `cmorize` is made of:

```python
from toypycmor.pipeline import validate_rule
from toypycmor.sources import open_inputs
from toypycmor.run import run as run_steps
from toypycmor.write import write

contract = rule.contract(run.identity, run.model)
pipeline = validate_rule(rule, contract)  # no data read yet
ds = open_inputs(contract, run.input_dir, units_table=run.units_table)
result = run_steps(pipeline, ds)  # lazy; checks after every step
print(result)  # the step record
ds.cmor.check(contract, scope="output")  # the raw input: most checks fail
result.dataset.cmor.check(contract, scope="output").ok  # True
write(result.dataset, contract, run.output_root, steps=[r.label for r in result.record])
```

## Writing a model step

```python
from toypycmor.steps import StepError, step


@step(requires={"inputs_present"}, provides={"dimensions_correct"}, kind="metadata")
def xios_time(ds, contract):
    """time_counter -> time, pressure_levels -> plev; drop time_centered and the XIOS bounds."""
    ...
```

`requires`, `provides` and `invalidates` name checks; `toypycmor.checks.CHECKS` lists all 22. A `metadata` step must not touch the data
values; the run checks that it didn't. A `describe` step (the built-in `set_*` steps) doesn't either, and belongs
at the end of the list: `validate` gives advice for any other step after it. A step never edits `.attrs` or `.encoding` in place
(`assign_attrs`, `assign_coords`), and raises `StepError` for input it can't handle honestly
instead of guessing.
