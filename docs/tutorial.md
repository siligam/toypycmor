# Tutorial: AWI-ESM3 output to CMIP7

This walks through the AWI-ESM3 example in `examples/awiesm3/` with synthetic data: a run file,
a rule set, a model step, and the two commands `diagnose` and `cmorize`. If you haven't written
a rule yet, start with [getting-started.md](getting-started.md), which builds one step by step.

To go through the same example one cell at a time, with each step and its checks shown in turn,
open the notebook `examples/awiesm3/tutorial.ipynb` (from the repository root):

```sh
uv run --with jupyterlab jupyter lab examples/awiesm3/tutorial.ipynb
```

## Setup

```sh
uv sync
uv run esgvoc use cmip7@2.5.11 universe@3.4.12   # the pinned vocabulary databases, once
uv run python examples/awiesm3/make_demo_input.py
cd examples/awiesm3
```

`make_demo_input.py` writes yearly files for 2000–2001 into `demo/outdata/`, named and shaped as
XIOS writes them (`atm_remapped_1m_tisr_2000-2000.nc`, with `time_counter`, `time_centered`
and XIOS global attributes). The values are random. `tisr` is written without a units attribute
on purpose.

## What is in the example

```
examples/awiesm3/
  run.yaml            what changes with every run: who made the data, where the files are
  rules.yaml          what stays the same for the model setup: grid, file names, shared steps, rules
  awiesm3/steps.py    model step xios_time
  awiesm3/units.py    units of XIOS variables that come without them
```

**The run file** holds what is particular to one run: who made the data, how the model wrote
it, where the files are, and which rule set to use.

```yaml
identity:
  activity_id: CMIP
  institution_id: AWI
  source_id: AWI-ESM3-5-2-cc-LR
  experiment_id: piControl
  variant_label: r1i1p1f1
  nominal_resolution: 100 km
  license_id: CC-BY-4.0
  parent:                        # the run piControl branched from (illustrative values)
    variant_label: r1i1p1f1
    time_units: days since 1850-01-01
    branch_time_in_parent: 1826
    branch_time_in_child: 0

model:
  accumulation_period: 1 hour    # LR: TSTEP=3600, output every step
  # finished_config: path/to/config/pi_finished_config.yaml   # optional: the run's years and period

input:
  directory: demo/outdata
  years: [2000, 2001]            # or, without them, the years of finished_config
  units: awiesm3.units:XIOS

output:
  root: demo/cmorized
  # years_per_file: 10           # optional: one file per 10 years instead of one for the run

rule_set: rules.yaml
select: [tas, rsut, ta, tasmax, tasmin]   # the rules to run when none are named
```

`accumulation_period` is how long the model accumulates radiation and precipitation before each
output: the time step times the output frequency (3600 s every step for LR, 6 hours for HR). The
data can't show it, so the run file says it once. If you also give `finished_config`, the path
to the run's esm-tools `finished_config.yaml`, `diagnose` and `cmorize` compare the period with
`oifs.time_step * oifs.output_step_freq` from that file and warn if they differ; it also gives
the run's years when the run file leaves `input.years` out. The run file's
value is still the one used.

A run file may also hold the rule set itself (`grid`, `input_pattern`, `fragments` and `rules`
written in it instead of `rule_set`). That suits a small, self-contained example; a separate rule
set is better once the same rules serve several experiments.

**The rule set** is what stays the same for the model setup: the grid, how the model names its
files, shared step lists and the rules.

```yaml
grid:
  label: g271
  description: OpenIFS TCO95 interpolated by XIOS to 400 longitude x 192 latitude points

input_pattern: 'atm_remapped_1m_{variable}_(?P<first>\d{4})-(?P<last>\d{4})\.nc$'   # {variable}: the input's name

fragments:
  finish: [set_time_bounds, set_time_midpoint, set_spatial_bounds,
           set_scalar_coordinates, set_coordinate_attributes, set_variable_attributes]
```

**A rule** is one output variable: its CMIP7 compound name, its named inputs with the units
expected of them, and the steps in order. The grid and the file names come from the rule set.

```yaml
rules:
  rsut:
    compound_name: atmos.rsut.tavg-u-hxy-u.mon.glb
    inputs: {tisr: J m-2, tsr: J m-2}
    steps:
      - linear_combination: {tisr: 1, tsr: -1}
      - awiesm3.steps:xios_time
      - deaccumulate
      - convert_units
      - use: finish
```

A step is written as its name, or as `name: parameters` when it has any. An input that doesn't
follow the file-name template says its own pattern:
`t: {units: K, pattern: 'atm_remapped_1m_pl_t_(?P<first>\d{4})-(?P<last>\d{4})\.nc$'}`. A rule can also give its
own `grid`, which replaces the rule set's for that rule.

`linear_combination` takes its terms as a mapping of input to factor, so `{tisr: 1, tsr: -1}` is
tisr minus tsr. The result is in the first input's units, which is why the order matters.

**Units on an input are an expectation, and they are optional.** `inputs: {2t: K}` says the rule
is written for data in K. If a file says `degC`, the run stops with `'2t' says units='degC', but
the rule expects 'K'`; nothing is converted behind your back. Leave the units out
(`inputs: [2t]`) and the check is off: the rule takes the units the file has and
`convert_units` converts from those. Both work. Declare the units when the rule is only right for
one kind of data, as `rsut` is for accumulated J m-2, and leave them out when any unit that
converts will do. Files that carry no units at all are a separate matter: the model's units table
(`awiesm3.units:XIOS`) fills those in, and only those, never over a file's own units. What it
fills in is assumed, not checked against the values: a file in °C that lost its units attribute
is labelled `K` and passes, with or without units on the rule. The `had no units; 'K' from ...`
note in the report is the only sign of it, so read that note.

Everything else about the output (units, standard name, cell methods, dimensions, the 19
pressure levels of `ta`) comes from the CMIP7 tables by the compound name. The rule doesn't
repeat it.

`use: finish` includes the fragment `finish` at that point: time and spatial bounds, scalar
coordinates, coordinate and variable attributes, the same for all four rules. A fragment is used
as it is. Anything that differs per rule (the terms above, the pressure levels of `ta`) stays in
the rule, and a rule that needs a different ending writes its steps out. In the step record and
the file's `history`, steps from a fragment carry its name (`5 set_time_bounds (finish)`).

`awiesm3.steps:xios_time` is a model step: an ordinary function in an ordinary module, named
`module:function`. Model code is an installed Python package: `examples/awiesm3` has its own
`pyproject.toml` and is part of this repo's uv workspace, so `uv sync` installs it. Another model's
steps go in a package of their own, installed with `uv pip install -e path/to/it`; nothing depends
on where the run file is, and Dask workers on a cluster import them as any package, provided it
is installed in the workers' environment too.

**YAML, strictly.** A value is text unless it is plainly a number or `true`/`false`: `no`, `off`,
`1:30` and `2000-01-01` stay text, and a repeated key is an error. Units that look like numbers
need quotes (`'1'`), as do values starting with `%` or `*`. A field of the wrong type is refused
with a hint, for instance `units: 1` ("put it in quotes to keep it text").

## Diagnose before writing

```sh
uv run toypycmor diagnose run.yaml rsut
```

<!-- output of: diagnose run.yaml rsut -->
```
rule rsut -> atmos.rsut.tavg-u-hxy-u.mon.glb
  rule       ok
    note: assumed of the input: coordinate_values_in_range, coordinates_monotonic, frequency_matches, input_units_match, inputs_present, time_method_matches
  vocabulary ok
  inputs     ok
    note: input_units_match: 'tisr' had no units; 'J m-2' from awiesm3.units:XIOS
    tisr
      2 file(s): atm_remapped_1m_tisr_2000-2000.nc .. atm_remapped_1m_tisr_2001-2001.nc
      tisr(time_counter=24, lat=8, lon=16) float32
      units: J m-2 (from awiesm3.units:XIOS); the rule expects 'J m-2'
      time_counter: 2000-01-16 .. 2001-12-16, mon (from time_counter_bounds), gregorian
    tsr
      ...
  run        ok
    note: chunks: the one output chunk (12.00 kiB) needs all 4 input chunks (24.00 kiB); input chunks up to 6.00 kiB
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

For a script or an agent, `diagnose --json` prints the same report as one JSON document: each
stage with its findings (check, subject, message, step) and notes, each input (files, variable,
sizes, dtype, units and the table they came from, the units the rule expects, and the time axis
with its first and last value, frequency and calendar), the steps that ran and the chunk hints. A wrong run file or rule name comes back as JSON too,
with its problems listed. The exit status is the same: 1 if any rule fails.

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
  the `chunks:` note reads the lazy graph, cut as `write` will store it: each output chunk traced
  back to the input chunks it needs. `write` stores whole time steps, at least 4 MiB a chunk;
  this example is smaller than that, so it is one chunk and needs all four input files, which is
  no warning at this size. It gives no peak number (DESIGN.md says why),
  but warns for four known patterns that run out of memory (all input at once, fan-out, a computed
  output, very large chunks). Daily input for a monthly variable is chunked by month, not by
  file, so each monthly output reads only its own month; with one chunk per year, the
  workers of a distributed cluster would each copy whole years.

Nothing is computed beyond what the checks need, and nothing is written.

## What a problem looks like

Take away one year of `tsr` and diagnose again:

<!-- output of: diagnose run.yaml rsut; without demo/outdata/atm_remapped_1m_tsr_2001-2001.nc -->
```
...
  inputs     failed
    input (tsr): input 'tsr': missing 2001-01..2001-12
...
    tsr
      not opened: input 'tsr': missing 2001-01..2001-12
  run        skipped
    note: skipped: the inputs didn't open
  not checked: the written file (diagnose writes nothing)
```

The run file's `years` say which months must be there, so a year missing at the start or the
end is named like one in the middle. That is why a run file must give them, or name the run's
`finished_config`, whose dates are then used. The inputs are not cut to their common part.
Other problems are named the same way:

| Problem | Reported as |
|---|---|
| a month missing in the files | `input 'tsr': missing 2000-07` |
| monthly means stamped on the 1st, without time bounds | `time 2000-01-01 is on a mon boundary and the files have no time bounds, ...; set input.time_stamps to start or end in the run file` |
| a file in °C under a rule expecting K | `'2t' says units='degC', but the rule expects 'K'` |
| no units in the file and none in the units table | `'tisr' has no units attribute; ... add it to the model's units table` |
| `deaccumulate` left out | `[4 convert_units] ... can't convert 'J m-2' to 'W m-2'` |
| no accumulation period anywhere | `period: no accumulation period: set model.accumulation_period in the run file` |
| `experiment_id = "picontrol"` | `'picontrol' is not a CMIP7 experiment term; did you mean 'piControl'?` |
| a step name typo | `no step 'set_time_bound'; did you mean 'set_time_bounds'?` |
| `xios_time` before `linear_combination` | `[1 xios_time] dimensions_correct (rsut): ... no output variable yet`, and `fix: moving step 2 linear_combination before step 1 xios_time makes the run pass` |
| `convert_units` moved to the end | runs as written, with `advice: [10 convert_units] order ...: runs after the describing step 4 set_time_bounds (finish) ...` |
| a model step that subtracts the time mean | `warning: every output chunk needs all 4 input chunks it depends on: Dask holds all of the input (...) at once` |
| yearly chunks of daily input for a monthly variable | `warning: one input chunk feeds up to 12 output chunks: on a distributed cluster several workers may each copy it` |
| a step that calls `.load()` or `.compute()` | `warning: the output is not lazy: a step computed it, so all of it (...) is in memory` |
| `convert_units` in `tas`, whose input is already in K | `3 convert_units changed nothing on this input; is it needed?` |

`diagnose` reports every stage it can reach in one go. A broken step list and a missing month
show up together.

## Write

```sh
uv run toypycmor cmorize run.yaml
```

<!-- output of: cmorize run.yaml -->
```
tas: .../examples/awiesm3/demo/cmorized/MIP-DRS7/CMIP7/CMIP/AWI/AWI-ESM3-5-2-cc-LR/piControl/r1i1p1f1/glb/mon/tas/tavg-h2m-hxy-u/g271/v20261218/tas_tavg-h2m-hxy-u_mon_glb_g271_AWI-ESM3-5-2-cc-LR_piControl_r1i1p1f1_200001-200112.nc
  values: 220.009 .. 309.981 K, mean 264.727; 0 of 3072 missing
rsut: .../demo/cmorized/.../rsut_tavg-u-hxy-u_mon_glb_g271_AWI-ESM3-5-2-cc-LR_piControl_r1i1p1f1_200001-200112.nc
  values: 30.4965 .. 193.059 W m-2, mean 110.616; 0 of 3072 missing
ta: .../demo/cmorized/.../ta_tavg-p19-hxy-air_mon_glb_g271_AWI-ESM3-5-2-cc-LR_piControl_r1i1p1f1_200001-200112.nc
  values: 190.001 .. 299.999 K, mean 245.025; 0 of 58368 missing
tasmax: .../demo/cmorized/.../tas_tmax-h2m-hxy-u_day_glb_g235_AWI-ESM3-5-2-cc-LR_piControl_r1i1p1f1_20000101-20011231.nc
  values: 285 .. 320 K, mean 302.509; 0 of 93568 missing
tasmin: .../demo/cmorized/.../tas_tmin-h2m-hxy-u_day_glb_g235_AWI-ESM3-5-2-cc-LR_piControl_r1i1p1f1_20000101-20011231.nc
  values: 215 .. 284.999 K, mean 250.027; 0 of 93568 missing
```

`tasmax` and `tasmin` are on the native grid (`g235`): AWI writes daily extremes only there,
not remapped, so their rules set their own grid with `type: unstructured`. The file has one cell
index `i` instead of `lat` and `lon`, with `latitude`, `longitude` and their cell vertices
(`vertices_latitude`, from XIOS's `bounds_lat`) on it.

Under each file are its values, read back from the file: range, mean and how many are missing.
An infinite value, a time step without one valid value, or nothing but missing values stops the
write; a range that looks wrong for the variable is for you to see.

With no rule names it runs the rules the run file selects (`select:`), or all of them if there is
no `select`. Name rules to run others: `cmorize run.yaml rsut ta`.

The example has two ways to make monthly `tas`: from monthly input (`tas`), and as a mean of
daily input (`tas_from_daily`). They would write the same file, so asking for both is refused
before anything is read:

```sh
uv run toypycmor cmorize run.yaml tas tas_from_daily
```

<!-- output of: cmorize run.yaml tas tas_from_daily -->
```
rules tas, tas_from_daily all write atmos.tas.tavg-h2m-hxy-u.mon.glb; name one of them
```

Directory and file names come from esgvoc's CMIP7 DRS (the `v2026…` directory is the date of the
run). Each file is written to a hidden temporary name, opened again, and checked: every output
check plus the global attributes against esgvoc. Only then is it renamed into place. An existing
file is not replaced unless `--overwrite` is given.

In the written `rsut`, the units are `W m-2`, the calendar is `proleptic_gregorian` (the input
says `gregorian`; CMIP7 asks for the new name, and for these dates the two are the same), each
file has its own `tracking_id`, and `history` lists the steps that ran.

## Long runs: one file per period

By default a rule writes one file for all the run's years. For a long run that is a huge file, and the
memory the run needs grows with it. `years_per_file: 10` in the run file's `output` section (it is
there, commented out, in the run file shown at the top of this tutorial) splits the run into files
of 10 years each. It needs known years: `input.years` or `model.finished_config`.

The files start at multiples of N, so a run from 1855 to 1881 gives 1855-1859, 1860-1869,
1870-1879 and 1880-1881; a run from 1850 to 2021 gives 1850-1859 up to 2020-2021. Each period is
opened, run and written on its own, one after the other. If one fails, the rule stops there and the
message says which period it was and which files were written before. The step list is the same for
every period, and no built-in step works across a year boundary, so the pieces don't depend on each other.

A period opens only its own files when the input pattern says which years a file holds, with the
named groups `first` and `last`, as the example rule set does:
`atm_remapped_1m_{variable}_(?P<first>\d{4})-(?P<last>\d{4})\.nc$`. Without them every file of
the run is opened, and the years are picked from the time axis afterwards.
`diagnose` notes it when a pattern without the groups makes it open files only to leave them out,
and when the files hold more years than `input.years` takes (a short test run, or a typo in the
years): `input '2t': the files hold 1850-2021; input.years takes 1850-1859`.

`--years FIRST LAST` restricts one call to some years of the run (they must lie inside `input.years`);
the range is split as usual, so the alignment stays on multiples of N. `toypycmor periods` prints the
pieces, one line per rule and period, tab separated, and nothing else:

```sh
uv run toypycmor periods run.yaml tas rsut
```

```
tas	2000	2009
tas	2010	2019
rsut	2000	2009
rsut	2010	2019
```

That is what a Slurm job array needs: one task per line. A sketch (names and limits are yours to set):

```sh
#!/bin/sh
#SBATCH --account=<project>
#SBATCH --partition=<partition>
#SBATCH --array=1-8          # the number of lines `toypycmor periods run.yaml tas rsut` prints
#SBATCH --mem=32G
#SBATCH --time=02:00:00

version=v20270115            # one version for all tasks: they may start on different days
line=$(uv run toypycmor periods run.yaml tas rsut | sed -n "${SLURM_ARRAY_TASK_ID}p")
rule=$(echo "$line" | cut -f1)
first=$(echo "$line" | cut -f2)
last=$(echo "$line" | cut -f3)
uv run toypycmor cmorize run.yaml "$rule" --years "$first" "$last" --threads 8 --version "$version"
```

Give every task the same `--version`: without it each file's directory gets the date its task ran.

Dask's threads bound the memory (more threads, more chunks in memory at once, at about the same
speed), so `cmorize` uses 8 by default. `--threads N` changes that. If you set `DASK_NUM_WORKERS`
and don't pass `--threads`, the environment wins.

## Writing your own rule

Add an entry to `rules:` and change four things from the closest example: the name, the compound
name, the input variable, and the steps. For surface (skin) temperature `ts` from the
OpenIFS variable `skt`:

```yaml
rules:
  ts:
    compound_name: atmos.ts.tavg-u-hxy-u.mon.glb
    inputs: {skt: K}
    steps:
      - awiesm3.steps:xios_time
      - rename_to_output
      - use: finish
```

You can start before you know the steps: a rule with only `compound_name` and `inputs` is a
draft. `diagnose` checks it against the vocabularies, opens its inputs, and lists everything the
input still lacks, each with the step that provides it (`time_bounds_present: provided by
set_time_bounds`). Add steps until that list is empty; `cmorize` refuses a draft.

The input's file name comes from `input_pattern`, and the grid from the top of the rule set.
The `K` in `{skt: K}` is the units the rule expects; a file in other units is refused, which is
the safe default for a new rule.
Then run `diagnose` on it (`uv run toypycmor diagnose run.yaml ts`). The compound name is looked
up in the CMIP7 tables, so a typo is refused with a suggestion, and everything about the output
(units, standard name, cell methods, dimensions) comes from the table entry. If the input is in
other units than the table's, add `convert_units`; if you leave out a step the data needs,
`diagnose` names it. `rename_to_output` needs no `input:` when the rule has one input.

Some conversions need a physical constant, which no units conversion can supply. `scale_by`
takes the constant with its units, so the rule shows it and the units follow from it. Daily
precipitation of liquid water in `m s-1` becomes `kg m-2 s-1` like this:

```yaml
      - scale_by: {multiply_by: 1000 kg m-3}    # water density
      - convert_units
```

Geopotential in `m2 s-2` becomes height in `m` with `scale_by: {divide_by: 9.80665 m s-2}`.
[examples/pycmor-core-atm](../examples/pycmor-core-atm/README.md) has 29 more rules, converted
from pycmor's AWI-ESM3 LR rules.

## Built-in steps

| Step | What it does |
|---|---|
| `rename_to_output` | rename an input variable to the output name (`2t` to `tas`); `input:` only if the rule has several |
| `linear_combination` | output = sum of factor × input, written `{tisr: 1, tsr: -1}`; the inputs are dropped |
| `deaccumulate` | divide an accumulated amount by the accumulation period: a rate |
| `scale_by` | multiply or divide by a constant with units (`multiply_by`, `divide_by`) |
| `convert_units` | convert to the table's units, spelled as the table spells them |
| `time_mean` | average to the compound name's frequency (daily to monthly) |
| `select_pressure_levels` | keep exactly the table's pressure levels, in its order and units |
| `set_time_bounds`, `set_time_midpoint` | time bounds, and time values at the midpoint of the bounds |
| `set_spatial_bounds` | latitude and longitude bounds halfway between points |
| `set_scalar_coordinates` | the table's scalar coordinates (height of 2 m for `tas`) |
| `set_coordinate_attributes`, `set_variable_attributes` | CF attributes from the table |

The six `set_*` steps (the last four rows) only describe the data and belong at the end; the
fragment `finish` in `rules.yaml` lists them.

## From Python

The same, step by step:

```python
from toypycmor.rules import load_run
from toypycmor.diagnose import diagnose
from toypycmor.cmorize import cmorize

run = load_run("run.yaml")  # also loads its rule set
rule = run.rules["rsut"]
print(diagnose(rule, run))
(written,) = cmorize(rule, run)  # a tuple: one file per period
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
write(  # overwrite: cmorize above wrote the same file
    result.dataset,
    contract,
    run.output_root,
    steps=[r.label for r in result.record],
    overwrite=True,
)
```

## Writing a model step

```python
from toypycmor.steps import StepError, step


@step(requires={"inputs_present"}, provides={"dimensions_correct"}, kind="metadata")
def xios_time(ds, contract):
    """time_counter -> time, pressure_levels -> plev; drop time_centered and the XIOS bounds."""
    ...
```

`requires`, `provides` and `invalidates` name checks; `toypycmor.checks.CHECKS` holds them all, and `docs/reference.md` describes each. A `metadata` step must not touch the data
values; the run checks that it didn't. A `describe` step (the built-in `set_*` steps) doesn't either, and belongs
at the end of the list: `validate` gives advice for any other step after it. A step never edits `.attrs` or `.encoding` in place
(`assign_attrs`, `assign_coords`), and raises `StepError` for input it can't handle honestly
instead of guessing.
