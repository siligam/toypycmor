# Getting started: your first rule

This guide is for someone who opens the repository for the first time and wants to turn one
model variable into a CMIP7 file. It builds one rule from nothing, a few lines at a time, and
after each change asks toypycmor what is still missing. That is the whole workflow; the
[tutorial](tutorial.md) then shows the finished example rules in more depth.

## What toypycmor does

You describe the output you want with a CMIP7 *compound name*, such as
`atmos.ts.tavg-u-hxy-u.mon.glb`. From it toypycmor builds a contract: units, dimensions,
attributes and file name, all from the CMIP7 tables and vocabularies. You then list *steps*
that turn the model output into that. Each step declares which checks it makes true, so
toypycmor can check the input against everything no step provides, before any step runs, and
say what the list still lacks; while running, it says which step broke what.

toypycmor is a prototype for trying ideas; for production CMORization use
[pycmor](https://github.com/esm-tools/pycmor).

## Setup

```sh
uv sync
uv run esgvoc use cmip7@2.5.11 universe@3.4.12   # the pinned vocabulary databases, once
uv run python examples/awiesm3/make_demo_input.py
cd examples/awiesm3
```

The last line but one writes small synthetic AWI-ESM3 output to `demo/outdata/`, named and
shaped like the real XIOS files. It includes skin temperature `skt`, which no rule uses yet.

## The two files

`examples/awiesm3` holds a working setup:

- `run.yaml` says what changes with every run: who made the data (institution, experiment,
  ...), where the input files are, and where the output goes. You set it up once per run.
- `rules.yaml` says what stays the same for the model: the grid, how input files are named,
  shared step lists, and one *rule* per output variable. This is the file you edit.

Run `diagnose` on a rule after every change. It reads the input but writes nothing.

## Step 1: name the output

We want surface temperature `ts`, monthly, from the model's `skt`. Add a rule at the end of
`rules.yaml` with a first guess at the compound name and the model variable with its units:

```yaml wrong-on-purpose
rules:
  ts:
    compound_name: atmos.ts.tavg-h2m-hxy-u.mon.glb
    inputs: {skt: K}
```

`uv run toypycmor diagnose run.yaml ts` says the guess is wrong, and lists what the tables have
for `ts`:

<!-- output of: diagnose run.yaml ts; with the rule above -->
```
run file .../examples/awiesm3/run.yaml:
  rule set .../examples/awiesm3/rules.yaml:
    rules.ts.compound_name: atmos.ts.tavg-h2m-hxy-u.mon.glb: no 'ts_tavg-h2m-hxy-u' in the atmos table (DR-1.2.2.6-v1.0.1); entries for 'ts': ['ts_tavg-u-hxy-is', 'ts_tavg-u-hxy-lnd', 'ts_tavg-u-hxy-u', 'ts_tpt-u-hs-u', 'ts_tpt-u-hxy-u']
```

A compound name is `realm.variable.branding.frequency.region`. The branding says how the
variable is sampled: `tavg-u-hxy-u` is a time mean (`tavg`) with no height (`u`) on a
horizontal grid (`hxy`) over all surface types (`u`). That is the one we want.

## Step 2: a draft

Fix the compound name. The rule has no steps yet, which makes it a *draft*: toypycmor won't
write it, but `diagnose` checks everything it can.

```yaml
rules:
  ts:
    compound_name: atmos.ts.tavg-u-hxy-u.mon.glb
    inputs: {skt: K}
```

<!-- output of: diagnose run.yaml ts; with the rule above -->
```
rule ts -> atmos.ts.tavg-u-hxy-u.mon.glb
  rule       failed
    steps: no steps yet (a draft): diagnose lists what the input still lacks
  vocabulary ok
  inputs     ok
    skt
      2 file(s): atm_remapped_1m_skt_1m_2000-2000.nc .. atm_remapped_1m_skt_1m_2001-2001.nc
      skt(time_counter=24, lat=8, lon=16) float32
      units: K; the rule expects 'K'
      time_counter: 2000-01-16 .. 2001-12-16, mon (from time_counter_bounds), gregorian
  run        failed
    [input] coordinate_attrs_correct (time, lat, lon): assumed of the input: no coordinate 'time'; ...
    [input] dimensions_correct (skt): assumed of the input: dimensions ('time_counter', 'lat', 'lon'), expected ('time', 'lat', 'lon')
    [input] fill_value_set (ts): assumed of the input: no 'ts'
    [input] output_present (ts): assumed of the input: no 'ts'; data variables: ['skt']
    [input] spatial_bounds_present (lat, lon): assumed of the input: ...
    [input] time_bounds_present (time_counter): assumed of the input: no bounds variable named by its 'bounds' attribute
    [input] time_midpoint_correct (time_counter): assumed of the input: no time bounds
    [input] variable_attrs_correct (ts): assumed of the input: no 'ts'
    note: coordinate_attrs_correct: provided by set_coordinate_attributes
    note: dimensions_correct: provided by awiesm3.steps:xios_time
    note: fill_value_set: provided by set_variable_attributes
    note: output_present: provided by rename_to_output, linear_combination
    note: spatial_bounds_present: provided by set_spatial_bounds
    note: time_bounds_present: provided by set_time_bounds
    note: time_midpoint_correct: provided by set_time_midpoint
    note: variable_attrs_correct: provided by set_variable_attributes
  not checked: the written file (diagnose writes nothing)
```

Read it from the top:

- **vocabulary ok**: the compound name, the identity and the grid *label* are valid CMIP7 terms.
  Whether the data really is on that grid is not checked here; the official checker does that.
- **inputs ok**: the `skt` files were found through the rule set's file name template, and
  this is what they hold: 24 months on an 8 x 16 grid, in K as the rule expects.
- **run failed**: the input checked against everything the output must be. Each `[input]`
  line is something no step does yet, and each `note` names the step that does it. The time
  axis is called `time_counter`, not `time`; there is no variable `ts`; bounds and attributes
  are missing.

That list is the to-do list for the rest of the rule.

## Step 3: the first steps

`xios_time` is a model step for AWI-ESM3 (in `awiesm3/steps.py`): it renames the XIOS time
axis. `rename_to_output` turns `skt` into `ts`. Add both:

```yaml
rules:
  ts:
    compound_name: atmos.ts.tavg-u-hxy-u.mon.glb
    inputs: {skt: K}
    steps:
      - awiesm3.steps:xios_time
      - rename_to_output
```

<!-- output of: diagnose run.yaml ts; with the rule above -->
```
rule ts -> atmos.ts.tavg-u-hxy-u.mon.glb
  rule       ok
...
  run        failed
    [input] coordinate_attrs_correct (time, lat, lon): assumed of the input: no coordinate 'time'; ...
    [input] fill_value_set (ts): assumed of the input: no 'ts'
    [input] spatial_bounds_present (lat, lon): assumed of the input: ...
    [input] time_bounds_present (time_counter): assumed of the input: no bounds variable named by its 'bounds' attribute
    [input] time_midpoint_correct (time_counter): assumed of the input: no time bounds
    [input] variable_attrs_correct (ts): assumed of the input: no 'ts'
    note: coordinate_attrs_correct: provided by set_coordinate_attributes
    note: fill_value_set: provided by set_variable_attributes
    note: spatial_bounds_present: provided by set_spatial_bounds
    note: time_bounds_present: provided by set_time_bounds
    note: time_midpoint_correct: provided by set_time_midpoint
    note: variable_attrs_correct: provided by set_variable_attributes
  not checked: the written file (diagnose writes nothing)
```

The rule is no longer a draft, and two lines are gone from the list. (The checks run on the
input before the first step, which is why the time axis is still `time_counter` here.)

## Step 4: finish

What is left is the same for nearly every variable: time and spatial bounds, the time
midpoint, coordinate and variable attributes from the table. The rule set has these as a
shared list, `finish`, at the top of `rules.yaml`. Use it:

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

<!-- output of: diagnose run.yaml ts; with the rule above -->
```
rule ts -> atmos.ts.tavg-u-hxy-u.mon.glb
  rule       ok
...
  run        ok
    note: chunks: the one output chunk (12.00 kiB) needs all 2 input chunks (12.00 kiB); input chunks up to 6.00 kiB
    steps that ran:
      1 xios_time: +dimensions_correct  [4 ms]
      2 rename_to_output: +output_present  [0 ms]
      3 set_time_bounds (finish): +bounds_shape_valid, bounds_values_consistent, time_bounds_present, time_midpoint_correct  [1 ms]
      4 set_time_midpoint (finish): +- (changed nothing)  [0 ms]
      5 set_spatial_bounds (finish): +spatial_bounds_present  [1 ms]
      6 set_scalar_coordinates (finish): +- (changed nothing)  [0 ms]
      7 set_coordinate_attributes (finish): +coordinate_attrs_correct  [1 ms]
      8 set_variable_attributes (finish): +fill_value_set, variable_attrs_correct  [0 ms]
  not checked: the written file (diagnose writes nothing)
```

Every stage is `ok`. "steps that ran" says what each step made true; "changed nothing" is
fine for steps from a shared list, which some variables don't need.

## Step 5: write

<!-- output of: cmorize run.yaml ts; with the rule above -->
```
ts: .../examples/awiesm3/demo/cmorized/MIP-DRS7/CMIP7/CMIP/AWI/AWI-ESM3-5-2-cc-LR/piControl/r1i1p1f1/glb/mon/ts/tavg-u-hxy-u/g271/v20261219/ts_tavg-u-hxy-u_mon_glb_g271_AWI-ESM3-5-2-cc-LR_piControl_r1i1p1f1_200001-200112.nc
  values: 215.018 .. 319.979 K, mean 266.97; 0 of 3072 missing
```

`cmorize` runs the same checks and then checks the written file too, values included: an
infinite value, a month without one valid value, or nothing but missing values fails. The
second line is worth a glance. A surface temperature of 0.3 or 300000 K means a units or
scaling mistake that no metadata check can see. To run `ts` with the
others by default, add it to `select` in `run.yaml`.

## The loop

1. Write the compound name and the inputs.
2. `diagnose`, and read the first stage that failed.
3. Change one thing: the name, the inputs, or the next step a note suggests.
4. Back to 2, until every stage says `ok`; then `cmorize`.

When the input is in other units than the table's, add `convert_units`; when a step is in the
wrong place, `diagnose` says which move fixes it. The [tutorial](tutorial.md) shows both, a
rule that combines two inputs, and how to write a model step.

## Where next

- [tutorial.md](tutorial.md): the example rules, what a problem looks like, Python use.
- [reference.md](reference.md): every run file and rule set key, every check and built-in step.
- [DESIGN.md](../DESIGN.md): why it works this way.
