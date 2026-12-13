# toypycmor: design

Draft, 2026-12-14. Second iteration. The first one (Aug–Dec 2026) is archived as
`toypycmor-archive` on the NAS Forgejo, tag `archive-2026-12-14`.

## What this is

A small prototype of an architecture for CMORization. It's meant as input for the joint AWI/DKRZ
pycmor talks in February 2027, not as a pycmor replacement. pycmor has the model knowledge and the
530 production rules; this repo shows a way to structure the core so that mistakes are caught
early and by name.

It covers a few variables on regular grids (`tas` and `ta`, monthly). The acceptance test is a
real production rule: AWI-ESM3 LR `tas` (OpenIFS `2t` via XIOS) from Jan's CMIP7 branch.

## The problem

In pycmor a pipeline is an ordered list of steps, each `step(data, rule_spec) -> data`. Nothing
says what a step needs from the data or what it guarantees afterwards. So:

- a rule that skips a step, or has two steps in the wrong order, runs to the end and writes a file
  that looks CMORized;
- config validation checks the YAML, not whether the pipeline makes sense (`validate.py`:
  `FIXME(PG): Should cross-check with pipelines.`);
- compliance is found out after the compute, from the checker report, if the rule asks for it;
- execution (Prefect, Dask) and model-specific code sit inside the core.

## The idea in one paragraph

A **contract** says what the output must look like, as a set of cheap named checks. **Steps**
declare which checks they need before they run and which they make true. The user still writes
the pipeline. The framework checks it when the config is loaded, checks the real data before and
after every step, and checks the result again after writing. Reading, writing and running live at
the edges, and model-specific steps come from plugins.

## Contract

A contract is built from four small frozen parts, each from its natural source:

| Part | Built from | Holds |
|------|------------|-------|
| `VariableSpec` | CMIP7 data request (CMIP6 tables as fallback) | units, standard_name, cell_methods, dimensions, frequency |
| `OutputIdentity` | experiment config + CVs via esgvoc | activity, source, experiment, variant, grid label, ... |
| `InputSpec` | the rule (model side) | model variable name, expected units, time dimension |
| `Processing` | rule or defaults | time method, tolerances, target levels, output dtype |

There is one way to build it: `build_contract(variable, identity, input, processing)`.

From these parts come two sets of checks:

- **Input checks**: expectations about the raw data, e.g. "`2t` is in K". They only check, never
  act. If one fails, nothing runs. A hint may fill in a missing value, never overwrite one. (The
  first iteration had a units hint that wrote `K` onto a file in °C, and every later check then
  passed.)
- **Output checks**: what CMOR requires, e.g. `units_correct`, `has_time_bounds`,
  `coordinates_monotonic`, required global attributes. Some are ported from cc-plugin-wcrp.

**Cost rule:** a check reads metadata and small coordinate or bounds arrays, never the data
variable. Then it's cheap on a login node, on lazy data, over a large archive. A test runs every
registered check on lazy data and fails if one reads the data variable.

`ds.cmor.check(contract)` returns, by name, which checks pass and which fail. It works on any
dataset, including existing output.

## Steps

A step is a plain function `(ds, contract) -> ds`, with a declaration:

```python
@step(requires={"has_variable", "units_known"}, provides={"units_correct"}, kind="data")
def convert_units(ds, contract): ...
```

- **`requires` / `provides`**: names of checks.
- **One provider per check.** Two steps that provide the same check are an error, also across
  plugins.
- **`kind`**: `metadata` steps must not change the data variable. `data` steps may change it but
  must stay lazy (no `.values`, no `.load()`). Both are enforced while running.
- Steps never import Dask or Prefect, and they never do I/O.

## Pipelines

The user writes the step list, as in pycmor today. Before anything runs, it's validated:

- every step exists;
- every step's `requires` is either true of the input or provided by an earlier step;
- together the steps cover the contract.

A mistake is reported by name ("`set_time_midpoint` needs `has_time_bounds`, which no earlier step
provides"). If the static check refuses a list, a **dry run** on the real data decides: metadata
steps really run, data steps only build the graph. That covers steps that bring along more than
they declare (a rename that carries `units: K`).

`diagnose()` is the same dry run as a report: what's missing, which steps will run, which aren't
needed, and where it would fail.

**Not automatic ordering.** The first iteration worked the order out from the declarations. That
went wrong on the first real rule. Declarations say what a step makes true, not what else it
changes, so the planner can't see side effects. A helper may *suggest* a list for the user to
write down, but what runs is always the list the user wrote.

## While running

Around every step:

1. its `requires` is checked on the real data;
2. it runs, with its `kind` enforced;
3. its `provides` is checked on the result;
4. any check that went from true to false is reported, naming this step and the step that had
   made it true.

After the last step, the whole contract is checked. A run adds the step list to the CF `history`
attribute.

## Edges

Not steps, and kept out of the core:

- **Input source**: directory, file pattern, years → lazy dataset. Gaps in monthly data are found
  and named before any step runs.
- **Output**: CMIP6 DRS directories and file names, files by years. Each file is written atomically,
  reopened and checked against the contract. A rule is written all or nothing: files go to a
  staging directory, and a manifest marks the rule as done.
- **Run record**: the contract parts, the steps that ran, the input files (size, mtime), plugin
  and toypycmor versions. It's enough to rerun the rule.
- **Runner**: rules → (source → pipeline → output). Done rules are skipped without opening the
  input. One failing rule doesn't stop the others.
- **Memory estimate**: from chunk sizes and each step's data access, before compute. Optional
  budget.
- **Model plugins**: packages with an entry point (`toypycmor.models`) that adds steps. A rule
  names its model, and its steps are added to the built-in ones. Plugin steps see a small
  documented view of the contract, not the whole object.

## Layout

```
src/toypycmor/
  checks/        contract parts, checks, build_contract   (no I/O, no Dask)
  steps/         @step, registry, built-in steps
  pipeline.py    validation, dry run, diagnose
  run.py         per-step checking, kinds, history
  io/            source, output layout, write, manifest, record
  runner.py      many rules
  plugins.py     entry points
  accessor.py    ds.cmor
tests/
examples/awiesm3/   the acceptance rule and a demo plugin
docs/               tutorial, lessons
```

Dependencies point one way: `checks` ← `steps` ← `pipeline` ← `run` ← `io`/`runner`.

## Not in scope

- Automatic step ordering as the way to run (see Pipelines).
- Running independent steps in parallel and merging the results. In the first iteration 16 of 21
  such pairs gave silently wrong results when merged, and the other 5 failed loudly. Dask already
  makes the data work inside one run parallel.
- More coverage (FESOM, hybrid levels, all variables). That's pycmor's job.
- Porting pycmor's domain code. Where needed, call pycmor or compare against it in a test. Ported
  code also brings its bugs along: the first iteration copied a DRS file-name bug that pycmor later
  fixed.
- Prefect.

## From the first iteration

Brought over, re-read, with their tests:

- frequency inference (`infer_freq`, with the upstream bug fixed);
- the checks and their cost test;
- the step decorator, registry and one-provider rule;
- the step-kind enforcement and the Dask load detection (it uses Dask internals: watch on
  upgrades);
- the edges (source, DRS, atomic write, manifest, record, runner);
- the fixes the AWI demo found (stale `coordinates` encoding, no institution in file names).

Left behind: the planner as the default, `make_contract` and its 36 parameters, the 20 plan and
design documents.

Lessons (longer version in `docs/lessons.md`):

- Check the real data, not the declarations. Every useful catch came from that.
- Input expectations are checks. A value that "helps" by overwriting hides wrong data.
- xarray loses or overwrites metadata in surprising ways: `.encoding` drops after arithmetic, and
  merges keep stale coordinates silently. Re-check after every step.
- Plan order from a `set` depended on the hash seed. Anything iterated must be sorted.

## Order of work

Each step ends with the AWI `tas` rule running as far as the step goes.

1. Contract parts, checks, `ds.cmor.check`, cost test.
2. Steps, registry, built-in steps for `tas`.
3. Pipeline validation, dry run, `diagnose`.
4. Per-step checks while running, kinds.
5. Output: DRS, atomic write, reopen check, manifest, record.
6. Input source, runner, AWI plugin as a package.
7. `ta` (vertical levels), memory estimate.
8. Tutorial and lessons.

## Decisions

- **CMIP7 first.** Variables are keyed by the CMIP7 compound name
  (`atmos.tas_tavg-h2m-hxy-u.mon.GLB`). The compound name gives frequency, region and the height
  coordinate directly. CMIP6 tables are a second source behind the same small interface, which
  returns a `VariableSpec`.
- **Controlled vocabularies from esgvoc** (Python API), including the global attributes whose
  values are CV texts (`experiment`, `institution`, `source`, ...). No hand-written CV fetching.
- **Our own rule format, not pycmor's.** A rule file maps directly onto the four contract parts
  plus the step list, so there's nothing to translate in between. pycmor's YAML grew around its
  design (inherited profiles, pipelines as dotted names, options mixed into the rule). Copying it
  would copy those decisions. If running pycmor rules is ever useful for comparison, that's a
  converter at the edge that reads a pycmor rule and writes ours, not a second input format.

- **Rule files are TOML**: simple, no implicit type surprises, read by `tomllib` from the standard
  library. Each file is checked against a schema on load, and errors name the rule and the field.
- **The name stays `toypycmor`.**
