# toypycmor: design

Status: prototype, December 2026.

## What this is

A small prototype of an architecture for CMORization. It's a side project to explore ideas for pycmor, not a
pycmor replacement. pycmor has the model knowledge and the production rules; this repo shows
a way to structure the core so that mistakes are caught early and by name. It doesn't copy pycmor's decisions.

Terms used below:

| Term | Meaning |
|------|---------|
| CMORization | turning a model's raw output into files that meet a CMIP standard (names, units, attributes, coordinates) |
| compound name | the CMIP7 identifier of one output variable, `atmos.tas.tavg-h2m-hxy-u.mon.glb` |
| XIOS | the I/O server OpenIFS writes its output with (`time_counter`, `time_centered`, its own bounds) |
| esgvoc | the Python package that serves the CMIP7 controlled vocabularies (terms, file names, directories) |
| LR / HR | AWI-ESM3's low and high resolution setups; they differ in time step and so in accumulation period |
| check | a cheap named test of a dataset against the contract (`units_correct`); steps declare which they need and make true |

It is driven by four cases, three of them from the AWI-ESM3 LR rules (pycmor branch `feat/cmip7-awiesm3-veg-hr`,
`awi-esm3-lr-variables/core_atm/`) and one synthetic. The tests run them on synthetic XIOS-like files; `tas`, `rsut`
and `ta` were also run on real AWI-ESM3 LR piControl output (1850) on Levante:

| Case | What it tests |
|------|---------------|
| `atmos.tas.tavg-h2m-hxy-u.mon.glb` from OpenIFS `2t` | one input, rename, scalar coordinate (height 2 m) |
| `atmos.rsut.tavg-u-hxy-u.mon.glb` = (`tisr` − `tsr`) / 3600 | two inputs, de-accumulation, J m-2 → W m-2 (derived) |
| `tas` monthly from synthetic daily input | a time mean, which changes the time axis |
| `atmos.ta.tavg-p19-hxy-air.mon.glb` | vertical axis, 19 pressure levels |

## The problem

In pycmor a pipeline is an ordered list of steps, each `step(data, rule_spec) -> data`. Nothing says what a step
needs from the data or what it guarantees afterwards. So:

- a rule that skips a step, or has two steps in the wrong order, runs to the end and writes a file that looks
  CMORized;
- config validation checks the YAML, not whether the pipeline makes sense (`validate.py`:
  `FIXME(PG): Should cross-check with pipelines.`);
- compliance is found out after the compute, from the checker report, if the rule asks for it;
- execution (Prefect, Dask) and model-specific code sit inside the core, and steps open files themselves.

## The idea in one paragraph

A **contract** says what the output must look like, as a set of cheap named checks. **Steps** declare which checks
they need, which they make true, and which they break. The user writes the pipeline. The framework checks it against the
steps' declarations before the input files are opened, then checks the real data before and after every step, and
checks the written file again. Most mistakes are caught by the checks on the data, not by the declarations (see
"Validation" for the numbers). Reading and writing live at the edges.

## Rules

One rule makes one output variable, from one or more named inputs. Rules are YAML, in two kinds of file:

- A **rule set** holds what stays the same for a model setup: the `grid`, an `input_pattern` (the model's file
  names with `{variable}` where the input's name goes), the `fragments`, and the `rules`, a mapping from rule name
  to rule.
- A **run file** holds what changes with every run: the identity (activity, source, experiment, variant), the
  model facts (`accumulation_period`, optional `finished_config`), `input`, `output`, the name of its `rule_set`
  file, and optionally `select`, the rules to run when none are named. A run file may hold the rule set inline
  instead (`grid`, `rules`, ...); naming a file and writing one inline is an error.

A file is checked field by field when it's loaded: unknown keys are errors (with "did you mean"), and every
problem of a file is reported at once, naming the file, the rule and the field
(`rules.rsut.inputs.tisr.unit: unknown key; did you mean 'units'?`). The examples are in `examples/awiesm3/`.
The plain sections (identity, model, input, output, grid, processing) and step parameters are frozen dataclasses
read by one reader, `toypycmor.schema`, so both report mistakes the same way; inputs, steps and fragments have
their own short spellings and are read by the loader.

```yaml
rules:
  rsut:
    compound_name: atmos.rsut.tavg-u-hxy-u.mon.glb
    inputs: {tisr: J m-2, tsr: J m-2}     # name: units; files come from input_pattern
    steps:
      - linear_combination: {tisr: 1, tsr: -1}   # input: factor; the first input's units are the result's
      - awiesm3.steps:xios_time      # model step: module:function, no registry overlay
      - deaccumulate                 # J m-2 -> J m-2 s-1 over the run's accumulation period
      - convert_units                # J m-2 s-1 -> W m-2, spelled as the table spells it
      - use: finish                  # shared fragment: bounds, coordinates, attributes
```

An input is `name: units`, or `name: {units, pattern, variable}` when its files don't follow the template, or a
bare name in a list (`inputs: [2t]`) when its units are left to the files. Declared units make the rule strict
(a file in other units stops the run); left out, `input_units_match` doesn't apply to that input and the file's own
units flow on, so `convert_units` converts from them. A rule's own `grid` replaces the
rule set's. A step is its name, or `name: parameters` when it has any. `rename_to_output` needs no `input:` when
the rule has one input.

The files are read as YAML 1.2's core scalars, strictly: only `true` and `false` are booleans (`no` and `off` stay
text), `1:30` and `2000-01-01` stay text, and a repeated key is an error rather than a silent overwrite. A value of
the wrong type is refused with a hint (`units: 1`: put it in quotes to keep it text). TOML was the first format;
it was dropped because a list of steps as `[[steps]]` tables repeated a key for every step, and one rule per
file scattered a run over many files.

Several outputs from the same input (tas monthly, daily, max) are several rules. Naming two rules that write the
same file is refused before anything is read.

Step parameters are checked against each step's schema when the pipeline is validated, not when the file is read.

**Fragments.** Most rules share most of their list (pycmor's AWI LR configuration: about 1150 rules on a few
dozen named pipelines, the largest used by 130). A rule includes a named fragment with `- use: finish`; the
fragments are a section of the rule set (`fragments: {finish: [...]}`). The limits are deliberate:

- A fragment has no per-rule parameters. What differs per rule (terms, levels, a period) stays in the rule, next
  to the step that uses it. pycmor shares whole pipelines and lets steps read loose rule keys (`lr_terms`,
  `lr_scale`); nothing shows or checks which step reads which key.
- A rule can't change a fragment (no skip or replace). If it needs something else, it writes its steps out.
- No fragments inside fragments.
- Expanded when the rule is loaded. Validation, `diagnose` and the file's `history` see the full list; each
  step's label names its fragment (`5 set_time_bounds (finish)`).

One `finish` fragment fits all four example rules because steps whose checks don't apply are no-ops:
`set_scalar_coordinates` adds nothing to `rsut` or `ta`, and its check is `na` there.

## Contract

Built by `build_contract(rule, run)` from five small frozen parts:

| Part | Built from | Holds |
|------|------------|-------|
| `VariableSpec` | compound name + vendored cmip7-cmor-tables | out_name, branded name, units, standard_name, cell_methods, dimensions, coordinate values, frequency, region, realm |
| `OutputIdentity` | run file, checked with esgvoc | activity, source, experiment, variant, institution, license, ... |
| `InputSpec` | the rule | named inputs: variable, file pattern, expected units |
| `Grid` | the rule | grid label, grid type (`regular` or `unstructured`), description; an `auxiliary` field that nothing uses yet |
| `Processing` | rule or defaults | output dtype, tolerances |

**Compound name.** `realm.root.branding.frequency.region`, with dots: `atmos.tas.tavg-h2m-hxy-u.mon.glb`. Case
is kept as written: realms are camel case (`seaIce`, `ocnBgchem`) and some regions upper case (`30S-90S`), so
lowercasing would break real names. The branded name `tas_tavg-h2m-hxy-u` is derived and must exist in the realm's
table. Frequency and region come from the name; everything else from the tables.

**Tables.** The CMIP7 CMOR tables from WCRP-CMIP/cmip7-cmor-tables, tag `DR-1.2.2.6-v1.0.1`, are vendored
(`CMIP7_<realm>.json`, `CMIP7_coordinate.json`). They are keyed by branded name and give the coordinate details the
data request doesn't (height2m = 2 m, the plev19 values). AWI production uses the same tables. The CMIP7 data
request API is not used: whether an experiment actually requests a variable is not checked.

**Controlled vocabularies, file names and directories** come from esgvoc 7.4.0 with the database pinned
(`cmip7` 2.5.11, installed with `esgvoc use cmip7@2.5.11 universe@3.4.12`, under `ESGVOC_HOME` if set). Only
`toypycmor.cv` imports esgvoc, and it refuses another database version. The universe database, the version the cmip7
database records it was built against, holds the registered grids (`g271`: 192 x 400 = 76800 cells); toypycmor doesn't
read it, but the official checker looks the grid label up there and checks the file's cell count. It gives the terms, the 29 required global attributes, file name and
directory, and esgvoc's global-attribute validator. Nothing hand-written for CVs.

`cv.check_contract` checks a contract before any data is read: every identity term (by the name used in files,
`piControl`, with a hint when only the case differs), the experiment belonging to the activity, the grid label and that
its region matches the compound name's, and that the compound name is one of its branded variable's CMIP7 compound
names (a valid name, not necessarily one an experiment requests).

The eight parent and branch attributes are optional in esgvoc's specs because they apply only when the experiment has
a parent, and its validator doesn't ask for them; cc-plugin-wcrp does, at high severity. The run file names the
parent run in `identity.parent` (variant, time units, both branch times; the model defaults to this run's). The
parent's activity, experiment and MIP era come from the experiment term (piControl: CMIP, piControl-spinup, CMIP7),
so they can't be wrong; given anyway, they must agree. `check_contract` refuses a missing section when the experiment
has a parent, and a section when it has none (amip). The branch times are written as doubles, as the specs type
them. The esm-tools configuration names the model's own spinup run (`ini_parent_exp_id`) and a parent date per
component, not CMIP terms, so nothing is read from it here.

`cell_measures` (`area: areacella`) comes from esgvoc's branded variable term; the vendored CMOR tables leave it empty.
The measure variable isn't written with the data (it is published once per grid), so the file lists it in the global
`external_variables`, as CF asks.

CMIP7 grid labels are registered grids, not CMIP6's `gr`/`gn`. AWI's 400 × 192 regular output grid is `g271`
("regular latitude-longitude, 0.9 × 0.9375 degree"), as in AWI's production mapping. The earlier version's `gr`
would have produced invalid file names.

A grid's `type` says how the file lays it out, and the vocabulary check refuses a type that doesn't match the
registered grid type (`g235` is `reduced_gaussian`: unstructured, as the official checker reads it). `regular`:
latitude and longitude are dimensions with `_bnds`. `unstructured`: one cell index dimension `i` in their place,
with `latitude` and `longitude` as auxiliary coordinates on it and their cell vertices in `vertices_latitude` and
`vertices_longitude` on (`i`, `vertices`), as CMOR writes native grids and esgvoc's grid variables name them. The
contract answers both (`dimension_axes`, `horizontal_axes`), so checks and steps don't ask the grid type themselves.
Cell vertices can't be inferred from the centres: `set_spatial_bounds` takes them from the input (XIOS
`bounds_lat`, kept by the input reader as a coordinate) and refuses without them. AWI's daily maximum and minimum
2 m temperature exist only on the native grid (`atmos_day_minmax_*`, 40320 cells).

## Checks

```python
@check("units_correct")
def units_correct(ds, contract) -> CheckResult: ...


CheckResult(name, status, subject, message)  # status: pass | fail | na
```

- **One global registry.** The contract decides which checks apply; a check that doesn't apply returns `na` (vertical
  checks on `tas`). No per-contract closures.
- **Variables by role.** The output role is the output name (`tas`) if present, otherwise, for a one-input rule,
  that input's variable (`2t` before the rename). A multi-input rule has no output until a step makes one. The time
  role is `time`, otherwise the one datetime dimension coordinate (`time_counter`). So `units_known` is answerable
  before the rename, and `dimensions_correct` says "(`time_counter`, `lat`, `lon`), expected (`time`, `lat`,
  `lon`)".
- **Input checks** are expectations about the raw data ("`2t` is in K"). They only check. An input without any
  units attribute fails too, since derived units need a start. Which units a model writes without saying so is a
  fact about the model, not about one rule: it lives once in the model module (`awiesm3.units:XIOS`), named by the
  run file (`input.units`). The input edge fills in from it only where a file has no units, never over units it
  has, and the check reports where they came from. The rule's per-input `units` stay a pure expectation. (The earlier version had a units hint that wrote `K`
  onto a file in °C, and every later check then passed.) The table is still an assumption about what the model
  writes, not a check on the values: a file in °C without a units attribute gets `K` and passes, declared units or
  not (tried: the written mean was off by 273). The report's note is the only trace.
- **Output checks** are what CMIP7 requires: units, standard_name, cell_methods, coordinates and bounds, all read
  from the tables (`must_have_bounds`, `stored_direction`, `valid_min`/`valid_max`, scalar values, requested
  levels). Several are ported from cc-plugin-wcrp. Global attributes come with esgvoc.
- **The official checker is the referee.** `tests/test_official_checker.py` runs cc-plugin-wcrp's `wcrp_cmip7`
  suite on the outputs of three example rules (`tas`, `rsut`, `ta`) and a native-grid daily maximum (`g235`, with
  its 40320 cells) from synthetic input. Every mandatory finding and
  warning must be listed in its `KNOWN`, with the reason it isn't fixed yet; a new one fails the tests, and so does
  an entry no output triggers any more. One is listed: the synthetic 8 x 16 grid is not `g271`'s 192 x 400. The
  same three rules on real AWI-ESM3 output on Levante (2026-12-19, by hand, not in CI) had no findings. The project's
  own checks say a file agrees with its contract; the checker is the closer answer to whether CMIP7 would take it.
- **Units compare by meaning** (`K` = `kelvin`) for inputs. Output units must also be spelled as the table spells
  them; the message says when they only differ in spelling. A missing variable is `fail` or `na`, never a pass.
- **Cost rule:** a check reads metadata and small coordinate or bounds arrays, never the data variable. A test runs
  every check on Dask data and fails if one computes the data variable.
- **Attestation.** Some properties can't be seen in the data: "is a time mean", "is de-accumulated". For those the
  check only sees what the input or a step wrote (`cell_methods`, units). That is said plainly where it applies.
- **How values were taken over time** (`time_method_matches`): the method word in the time part of `cell_methods`
  (`mean`, `point`, `maximum`) must be the table's. XIOS writes it on every variable (`time: mean (interval: 6 h)`,
  also `online_operation`), so monthly XIOS means pass as they are; `time_mean` writes `time: mean`;
  `linear_combination` keeps its terms' method, the same for all. `set_variable_attributes` requires the check
  before it writes the table's string, so the stamp can't hide a mismatch: AWI-ESM3's `mx2t` (a mean of 6-hourly
  maxima) is refused for `tasmax`, which the table says is a maximum. Not compared: masks (`where land`), and
  climatological methods (`within days ... over days`), which are refused because no step makes them.

One `Finding` type (check, subject, message, step) is used by validation, `diagnose`, the run and the reopen check.

`ds.cmor.check(contract)` returns the results by name. It works on any dataset, including existing output.

## Steps

```python
@dataclass(frozen=True)
class LinearCombination:
    terms: tuple[Term, ...]

    def problems(self, contract) -> list[str]: ...  # optional: checks that need the contract


@step(
    requires={"inputs_present", "input_units_match"},
    provides={"output_present", "units_known"},
    kind="data",
    params=LinearCombination,
)
def linear_combination(ds, contract, params): ...
```

- A step is a plain function. It gets the dataset, the read-only contract and, if it has any, its parameters as a
  frozen dataclass built from the rule. It returns a dataset and passes nothing else on.
- Steps never edit `.attrs` or `.encoding` in place: xarray shares those dicts between shallow copies, so an
  in-place edit would change the step's input too. A test runs every case and compares the input before and after.
- **`requires` / `provides` / `invalidates`**: names of checks. A time mean invalidates the time bounds; a regrid
  invalidates the spatial bounds. Steps break checks on purpose, so they say so.
- **`kind`**: `metadata` steps must not change the data variable; `data` steps may, and should stay lazy (not enforced
  by the run; a test checks the four cases stay lazy, and `diagnose` warns when the output was computed);
  `describe` steps must not change it either, and describe the final result (bounds, coordinates, attributes from
  the table). The built-in `set_*` steps are `describe` steps. A step that runs after one can undo what it set, so
  `validate()` gives *advice* for it (move it before the first describe step) without refusing the list.
- Two steps may provide the same check. The user picks one in the list.
- Steps never open files and never import Dask or Prefect. Not built yet: `Grid.auxiliary` keeps a place for files a
  step would need (mesh, weights, areacella), to be opened at the edge and handed in; nothing reads it today.
- Model steps live in ordinary modules and are named `module:function` in the rule (`awiesm3.steps:xios_time` in
  `examples/awiesm3/`). They use the same `@step` decorator; there is no registry to add them to. Model code is an
  installed package (`examples/awiesm3` has its own `pyproject.toml` and is a uv workspace member). Earlier, the
  command put the run file's directory on `sys.path`, so a run file kept elsewhere (Levante) couldn't find steps the rule set
  names, and Dask workers on a cluster never see a path change made in the main process.
- **Units are derived, never declared.** Each step's result units follow from its input's: `linear_combination`
  adds terms in the first term's units (others converted; terms that measure different things are refused), and
  `deaccumulate` divides by the accumulation period in seconds, so `J m-2` becomes `J m-2 s-1`. The period is set
  by the model's time step and output frequency (LR 1 hour, HR 6 hours), not by the variable, so it is set once in
  the run file (`model.accumulation_period`); a step's own `period` overrides it for one rule. `convert_units` then
  goes to the table's units. A forgotten or wrong step shows up as a units error (`can't convert 'J m-2' to
  'W m-2'`), not as numbers off by 3600. pycmor's rules write the factor and the result units by hand
  (`lr_terms` ±1/3600 with `lr_units`); nothing checks that the two agree.
  Conversions that need a physical constant are `scale_by` steps that show the constant and its units
  (`multiply_by = "1000 kg m-3"` takes precipitation from `m s-1` to `kg m-2 s-1`; `divide_by = "9.80665 m s-2"`
  takes geopotential to height), so the units still follow from the steps and `convert_units` does the rest.
  pycmor has these constants inside one scale factor per rule (0.2777 = 1000/3600, 0.10197 = 1/9.80665).
  A period copied from another setup would still give the right units and wrong numbers, so the run file can
  name the run's esm-tools `finished_config.yaml` (`model.finished_config`, relative to the run file). The model's
  `oifs.time_step * oifs.output_step_freq` (LR: 3600 s * 1) is compared with `accumulation_period`: `diagnose` notes a
  disagreement and `cmorize` warns (`ConfigMismatchWarning`). The run file's value is still the one used, and
  nothing else is read from that file (`toypycmor.esmtools`).
- Built-ins: `rename_to_output`, `linear_combination`, `deaccumulate`, `scale_by`, `convert_units`, `time_mean`, `set_time_bounds`,
  `set_time_midpoint`, `set_spatial_bounds`, `select_pressure_levels`, `set_scalar_coordinates`,
  `set_coordinate_attributes`, `set_variable_attributes`.
- A step refuses what it can't do honestly: `time_mean` refuses incomplete periods (24 of 29 February days) and
  input that isn't finer than the target. Its means weight each step by its period's length (a yearly mean of
  monthly means counts January 31 days, February 28), which a plain resampled mean doesn't; `select_pressure_levels` names missing levels instead of interpolating.

## Validation, before any data is read

`validate()` runs in `cmorize` and `diagnose`, before the input files are opened (loading a rule only parses it):

1. every step exists and its parameters match its schema;
2. the list must end with every applicable output check holding. A check is not applicable when the contract alone
   rules it out (vertical levels for tas); each check says so through `applies(contract)`. An applicable check no
   step provides is *assumed of the input*: the raw data must already satisfy it (XIOS latitudes are in range). Input
   checks are assumptions too. The run checks all assumptions before the first step;
3. walking the list, each step's `requires` holds at that point: assumed, provided earlier and not invalidated since,
   or not applicable;
4. every check a step invalidates is provided again later;
5. the compound name's frequency is one toypycmor can write a file for (`toypycmor.cv.FILE_NAME_FREQUENCIES`:
   mon, day, yr). Valid frequencies are the vocabulary check's job; this one is about toypycmor, so a 6-hourly
   rule is refused here and not when writing, after the steps have run.

Every problem is reported at once, by step and check:

```
[6 set_time_midpoint] time_bounds_present (set_time_midpoint): required, but step 5 time_mean invalidated it
    and nothing provides it again before
[4 set_time_bounds] frequency_matches (set_time_bounds): required, but only provided later, by step 6 time_mean;
    move that step earlier
```

The validated pipeline lists what it assumes of the input, so a forgotten step shows up as an assumption
(`variable_attrs_correct` assumed of raw XIOS output) before it shows up as a failed run.

What this catches by itself is limited: a step is refused here only when a later step `requires` what it provides.
Otherwise what it provides becomes an assumption, and the run tests that against the opened input before the first
step. Removing each step of the four example rules in turn (`tests/test_step_removal.py`, synthetic input): 4 of 37
removals were refused by validation, 29 of 37 by the assumption checks on the opened input, 1 of 37 at a later step,
and 3 of 37 wrote the same file because the step did nothing for that rule. None wrote a different file. So the
declarations name the step to add, but the checks on the data do most of the catching.

`diagnose()` goes further and opens the inputs: which input checks fail, and a dry run of the list (metadata and describe steps
really run, data steps only build the graph) to show where the real data differs from the declarations. The dry
run also names steps the rule wrote that changed nothing on this input (same data objects, attributes and
encodings; fragment steps are left out), and when it stops, it tries each later step once in front of the failing
one and suggests the moves that make the run pass.

After a good dry run `diagnose()` adds chunk hints for the write (`toypycmor.memory`), from the lazy graph and the
chunk shapes only. Each output chunk is traced back through the Dask graph to the input chunks it needs. The note says
how many output chunks there are, how many input chunks the worst one needs and how large the input chunks are, and
it warns for the patterns that run out of memory: every output chunk needs all of the input (a step subtracts the
time mean or rechunks along time), one input chunk feeds several output chunks (fan-out: copies on a cluster), a step
already computed the output, input that isn't lazy, and input chunks above Dask's guidance of 1 GB. Steps declare
nothing for this: the graph shows it.

There is no peak number, on purpose. Measured on Levante (2026-12-14, 4 nodes, 16 workers or 4, 1 to 16 threads each,
8 years of daily 720 × 1440 input in monthly chunks of 123 MiB), one running task took 2.3 × its input chunk, but
memory grew far slower than threads: 16 threads held about 6 chunks, not 16. Dask hands a worker only about as many
input reads as it has threads ([root task queuing](https://blog.dask.org/2022/11/15/queuing)), and they queue. So
"threads × chunk × a factor" was too low at 1 to 2 threads and 2 to 5 times too high at 8 to 16 for any one factor.
An upper bound counted as [Cubed](https://cubed-dev.github.io/cubed/user-guide/memory.html) counts a task (4 × the
input chunks per running task, plus the worker itself) was never below the measured peak, but 1.7 times above it with
one thread and 10 times with sixteen, and it warned about a 2 GiB worker limit the run fitted in easily. How many reads
run at once is up to the scheduler and the file locks, not the graph; the hints keep what the graph does show.

Fan-out, measured: with yearly chunks of daily input and monthly outputs, 16 workers copied 29 to 60 GB between them
and held up to 4.6 GiB each. The input edge avoids it by chunking finer-than-output input by output period (below):
then nothing is copied and each worker held under 0.8 GiB.

Order and correctness: `validate()` accepts any list in which each step's `requires` hold, so a step that needs
something it doesn't declare lets a wrong order through, and the run writes a different file without failing.
`tests/test_order.py` runs a fixed, seeded sample of 40 of the orders `validate()` accepts for each example rule
(out of 2,106 to 44,550) on synthetic input, and requires each to stop or give an identical dataset in memory; no
file is written, so differences that only show in encoding are not seen. It can only find the missing declarations
those orders expose, and the declarations are written by hand. When it was added it found four; when it fails, fix
the declarations.

## Running

The input edge always gives Dask-backed data. `run(pipeline, ds)` (or `ds.cmor.run(pipeline)`):

1. checks everything the pipeline assumes of the input, before the first step. Input checks are checked here only:
   they describe the raw input, and after a rename "`2t` is missing" is expected;
2. around every step:
   1. its `requires` is checked on the real data;
   2. it runs; a `StepError` stops the run with the step's own message;
   3. its `provides` is checked on the result;
   4. an output check that went from true to false and isn't in `invalidates` is reported, naming this step and the
      step that had made it true ("true since step 1 set_spatial_bounds; this step broke it");
   5. for a `metadata` or `describe` step, the input and output variables must still be the same arrays (same Dask graph name, or
      the same numpy buffer). Nothing is computed to find out;
3. at the end every output check must pass or be `na`.

The first step with a problem stops the run. The result carries a record: per step, which checks it made true, which
it invalidated, and whether it changed nothing at all (same variables, data objects, attributes and encodings). Nothing reads the data during a run; a test counts reads on all four cases. The step list goes
into the CF `history` attribute when the file is written.

## Edges

- **Input:** `open_inputs(contract, directory, years=...)`. Each named input's `pattern` (a regular expression on the
  file name) selects its files; they are opened with Dask, one chunk per file, keeping only the input's variable.
  Input finer than the output (daily for a monthly mean) gets one chunk per output period instead, cut before Dask
  reads, so each output chunk depends on its own input chunks only. Dates are numpy datetime64 when xarray can decode
  every file's that way, and cftime for all files otherwise (dates from 2262-04-12 on, standard-calendar dates
  before 1582, other calendars): a run crossing 2262 had datetime64 and cftime files that could not be combined.
  Named inputs are merged with `join="exact"`: inputs that don't line up (one a year short) are refused, never cut to
  the common part. Gaps and duplicates are named as ranges before any step runs (`missing 2000-03..2000-05,
  2001-11`), stepping through the data's own calendar, for daily, monthly and yearly input. The model's global
  attributes are dropped; variable attributes (units) are kept. (`xr.merge(combine_attrs="drop")` drops both.)
  With time bounds, each time value is moved to the middle of its cell before any step runs (copies such as XIOS's
  `time_centered` move with it), and the bounds are then dropped. The output's bounds are rebuilt from the time
  value, so a mean stamped at the end of its period (January at 1 February) would otherwise be written one period
  late, with every check passing. `diagnose` says how many values moved; XIOS stamps the middle, so none do.
  Without bounds, a value inside its period is read as it is, but one exactly on a period boundary (2000-02-01 for
  monthly data) is the start of one period or the end of the one before. Such input is refused until the run file
  says which (`input.time_stamps: start | middle | end`); `start` and `end` move each value to the middle of its
  period before the years are selected and the gaps checked. Output of instantaneous values (`time: point`) keeps
  its stamps.
- **Run file:** `model: accumulation_period` (and optionally `finished_config`), `input: directory, years, units` (the model's units table) and `output: root, time_units`, paths relative to the run file.
  `input.years` are required, or taken from the run's esm-tools `finished_config` (`general.initial_date` up to
  `final_date`); with neither, the run file is refused. The gap check covers exactly those years, so a missing
  first or last year, or a run still writing its last one, is named, not written as a shorter file. Years given
  outside the configuration's dates get a warning. (In Python, `RunConfig(years=None)` still means "every file".)
  `cmorize(rule, run)` does validation, the vocabulary check, input, run and write, in that order: everything that
  can be checked without data is checked before the files are opened.
- **Output:** `write(ds, contract, root)`. The contract is checked against the vocabularies and the data against every
  output check first; either failing stops before anything is written. The file name and directory come from esgvoc
  (no institution in CMIP7 file names). The file is written to a hidden temporary name, reopened from disk, checked
  with the output checks and the *file* checks (`global_attributes_valid` through esgvoc, `global_attributes_match`
  against the contract: valid terms can still be the wrong ones), and only then renamed. The values are read back
  from it one on-disk chunk at a time and summarized (range, mean, missing); an infinite value (also what a value too
  large for float32 becomes), a time step without one valid value, or nothing but missing values fails. The tables
  give no plausible ranges, so the range is shown, not judged. The summary reads the output file, not the input
  again: the graph `to_netcdf` returns is already fused, so reductions computed with it would read the input twice.
  An existing file is not replaced without `overwrite=True`.
- Each file gets its own `tracking_id` and `creation_date`; `history` lists the steps that ran. The input calendar is
  kept, by the name CMIP7 asks for: `gregorian` and `standard` dates from 1582-10-15 on (bounds included), where the
  two are the same, are written `proleptic_gregorian`; a file with earlier dates keeps `standard`. Dates held as
  cftime are read back as cftime. Time and its bounds are written as float64 in `days since 1850-01-01` (AWI production's choice; a
  parameter): midpoints fall at 12:00, which integer days can't hold. The output variable gets both `_FillValue` and
  `missing_value` (1e20, in its own type): CF accepts either, CMIP7's checker (cc-plugin-wcrp) wants both, and the
  `fill_value_set` check asks for both. Coordinates and bounds get neither, and
  bounds no `coordinates` attribute (xarray would list the scalar height on them). The output variable is compressed
  as CMOR does (deflate level 1, shuffle). Its on-disk chunks are whole time steps, as many as make 4 MiB, and at
  most 64 chunks: CMIP7 wants chunks of at least 4 MiB unless there is one, and the whole chunk index before the
  data, and HDF5's first index node holds 64 (the official checker found both, tried up to 183 chunks). Dask chunks
  whose boundaries don't fall on on-disk ones are cut the same way along time before writing: netCDF chunks spanning
  several Dask chunks are recompressed once per Dask chunk (74 s instead of 4 s for 400 MB on Levante). A Dask chunk
  holding several on-disk chunks (a real year file, 67 MiB for `ta`) is left whole: cut, one input chunk would feed
  12 tasks. A small file is one chunk. Coordinates and bounds are stored as double, as CMIP7 asks: XIOS stores
  `pressure_levels` as float32, and that storage type stayed in the encoding (found on the real `ta`). How the input was stored (XIOS writes blosc_zstd with one chunk per time
  step, which netCDF refuses to write back) is dropped from every variable.

Possible later, when the core is settled: all-or-nothing output per rule with a manifest, a run
record that can re-run a rule, a runner for many rules, discovery of installed model packages (entry points).

## Layout

```
src/toypycmor/
  contract/      compound name, parts, variable entry, build_contract
  checks/        CheckResult, Finding, roles, registry; input, output and file checks
  steps/         @step, built-in steps
  rules/         rule set and run files (YAML): strict reader, format and loader
  schema.py      YAML values into frozen dataclasses, every problem with its field path
  pipeline.py    validation of a step list, before any data is read
  run.py         per-step checking, history
  sources.py     input edge: find, open, merge, gap check
  write.py       output edge: atomic write, reopen, check
  cmorize.py     one rule from input files to a checked file
  diagnose.py    everything cmorize would find, without writing
  cli.py         toypycmor diagnose|cmorize
  accessor.py    ds.cmor
  cv.py          CMIP7 vocabularies, file names, directories (the only esgvoc import)
  units.py, timeaxis.py, infer_freq.py   helpers
  esmtools.py    comparison of the accumulation period with esm-tools' finished_config.yaml
  memory.py      chunk hints for the write, from the lazy graph
  reference.py   docs/reference.md: file keys from the loader's dataclasses, checks and steps from the registries
  data/          vendored cmip7-cmor-tables (tag in data/README.md)
tests/           one file per module or topic (test_steps, test_order, test_input_checks, ...); conftest.py builds
                 the acceptance contracts and matching datasets
examples/awiesm3/        run file and rule set (YAML), the model step and units modules, tutorial notebook
examples/pycmor-core-atm/  pycmor's 30 core_atm rules converted by a script; 29 run on random data and match
                           pycmor's formulas (pycmor itself is not run; not part of the tests)
docs/            tutorial; reference of file keys, checks and steps (generated)
```

Dependencies point one way: `data` ← `contract` ← `checks` ← `steps` ← `pipeline` ← `run` ← `cmorize`, `diagnose` ←
`cli`. `schema` imports nothing from toypycmor; `steps` (through `pipeline`) and `rules` use it. `rules`, `sources`,
`write` and `cv` sit beside that line: they use `contract`, `checks` and the helpers, never
`steps`, `pipeline` or `run`.

## Not in scope

- Automatic step ordering. The earlier version worked the order out from the declarations; on the first real rule
  it scheduled a units step that wasn't needed, because declarations don't show side effects. Advice and the
  moves `diagnose()` suggests are as far as it goes; what runs is always the list the user wrote.
- Running independent steps in parallel and merging the results. Dask already makes the data work parallel.
- More coverage (FESOM meshes, remapping, hybrid levels). That's pycmor's job; the `Grid` part leaves room.
- CMIP6 tables and DRS. CMIP7 first.
- Porting pycmor's domain code. Nothing here calls pycmor; the core_atm comparison checks against pycmor's
  formulas, by hand-run script.
- Prefect.

## What was left out on purpose

An earlier version of this prototype (August to December 2026) is not part of this repository. Its automatic step
planner, its contract factory with 36 parameters, checks written as closures, the CMIP6 vocabulary code, YAML
configuration and the parallel per-year writer were not carried over. What was kept, re-read and adapted: frequency
inference, the check and step bodies, per-step checking, static validation of a user-written list, the atomic write
with reopen check, the input source with its gap check, and chunking.

Regression tests carried over from bugs it found: stale `coordinates` encoding after a rename; no institution in
file names; one `tracking_id` shared by all yearly files of a rule; the input calendar overwritten on write;
`_FillValue` on coordinates and bounds.

## Lessons

- Check the real data, not the declarations. Every useful catch came from that.
- Checks must find variables by role. Looking up the output name made every check before the rename unanswerable,
  and the workaround (a dry run as referee) ran everything twice.
- Steps break checks on purpose. Without `invalidates`, a time mean looks like a bug.
- Input expectations are checks. A value that "helps" by overwriting hides wrong data.
- Independent steps are not safe to run in parallel and merge: 16 of 21 such pairs gave silently wrong results.
- xarray loses or overwrites metadata in surprising ways: `.encoding` drops after arithmetic, merges keep stale
  coordinates. Re-check after every step.
- Anything iterated must be sorted. Plan order from a `set` depended on the hash seed.

## Pinned versions

| What | Version |
|------|---------|
| cmip7-cmor-tables (vendored) | `DR-1.2.2.6-v1.0.1` |
| esgvoc | 7.4.0, databases cmip7 2.5.11 and universe 3.4.12 |
| CMIP7 data request (later) | `CMIP7-data-request-api` 1.6.1, content v1.2.2.6 |
| Tooling | uv, ruff, ty 1.5 (no mypy), pytest |
