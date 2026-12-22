# toypycmor

[![CI](https://github.com/siligam/toypycmor/actions/workflows/ci.yml/badge.svg)](https://github.com/siligam/toypycmor/actions/workflows/ci.yml)

> **This repo is archived. Its successor is [mipwright](https://github.com/siligam/mipwright)**
> ([documentation](https://siligam.github.io/mipwright/)), started from scratch with what was learned
> here. toypycmor stays readable, but isn't developed any further.

A small prototype of an architecture for CMORization. It is a side project to try one idea:
treat CMORization as "make this dataset meet a contract" instead of "run this list of steps".

- A **contract** says what the output must look like (built from the CMIP7 tables and the
  controlled vocabularies).
- **Steps** say what they need and what they provide.
- The **data is checked** before and after every step, on metadata only, so a mistake is named
  at the step that caused it, not found in a compliance report after the compute.

It is not a replacement for [pycmor](https://github.com/esm-tools/pycmor). pycmor is in production
and carries a lot of model knowledge that this prototype doesn't have. The point of this repo is
to find out which of these ideas would be useful there, and to be honest about where they are
weak. See [How it compares with pycmor](#how-it-compares-with-pycmor).

## What a rule looks like

A rule is a few lines of YAML: the output variable, its named inputs with the units expected of
them, and the steps, written in the order they should run. Rules sit in a rule set that is the same
for every experiment of a model setup (grid, how the model names its files, shared step lists);
a small run file says who made the data and where the files are. This is the top-of-atmosphere
outgoing shortwave radiation of AWI-ESM3 LR, computed from two accumulated inputs (the full files
are `examples/awiesm3/rules.yaml` and `run.yaml`):

```yaml
rsut:
  compound_name: atmos.rsut.tavg-u-hxy-u.mon.glb
  inputs: {tisr: J m-2, tsr: J m-2}
  steps:
    - linear_combination: {tisr: 1, tsr: -1}   # tisr - tsr
    - awiesm3.steps:xios_time                  # a model step, kept outside the core
    - deaccumulate                             # J m-2 -> J m-2 s-1
    - convert_units                            # -> W m-2, as the CMOR table spells it
    - use: finish                              # shared step list: bounds, coordinates, attributes
```

Every step is declared with what it `requires`, what it `provides` and what it `invalidates`.
A misspelled step, bad parameters, or a step whose `requires` nothing before it provides is
refused before any data is read. A step left out or put in the wrong place usually shows up a
little later: whatever no step provides is assumed of the input, and checked on the opened input
files before the first step runs; a step that can't work on what it gets stops the run there.
Either way the message names the step and the check. Removing each step of the example rules in
turn, 4 of 37 removals were refused by the declarations alone, 29 by the checks on the input, 1 at
a later step, and 3 changed nothing; none wrote a different file (`tests/test_step_removal.py`).
The order is always the one you wrote: toypycmor gives advice, it never reorders.

## What it does today

- Rules and a run file in YAML, and named step lists ("fragments") that rules share. The rule set
  names its grid and its input file pattern once, so a rule is only what is particular to it.
- The contract from the vendored CMIP7 CMOR tables and
  [esgvoc](https://github.com/ESGF/esgf-vocab) (pinned database): terms, the required global
  attributes, file names and directories.
- Cheap named checks on metadata and small coordinate arrays (never the data variable), run before
  and after every step on the real data. Several are ported from
  [cc-plugin-wcrp](https://github.com/ESGF/cc-plugin-wcrp), which the tests also run as referee on
  three example outputs from synthetic data: its remaining mandatory findings and warnings are
  listed, each with its reason (one: the synthetic grid is smaller than the grid it is labelled).
- `diagnose`: every stage it can reach reported in one pass, without writing anything: the rule,
  the vocabularies, the inputs, and the steps on lazy data (skipped when the rule or the inputs
  fail). It names steps that did nothing, suggests
  a move when a run stops, and gives hints on how input chunks map to output chunks.
- The output file is reopened from disk and checked again before it is put in place, values
  included: no infinite values, no empty time steps, and a range and mean to look at.
- The years of a run, from the run file or from the run's esm-tools `finished_config.yaml`, which
  is also compared with the run file's accumulation period.
- `cell_measures` and `external_variables` from esgvoc, the eight parent attributes from the run
  file.
- Six example rules for AWI-ESM3 LR: `tas`, `rsut`, `ta`, `tasmax` and `tasmin` (daily extremes
  on the native grid, `g235`), and `tas_from_daily` (a test rule, not one AWI uses). All six run on
  synthetic data in the tests. `tas`, `rsut` and `ta` were also run by hand on real AWI-ESM3 LR
  piControl output (1850), and all five AWI rules on esm-hist output (1850-1859; tasmax and
  tasmin 1850-1851, equal to the input values) on Levante, where the official checker found
  nothing; those runs are not part of the tests.

## What it does not do

- Regular grids, and unstructured atmosphere grids whose cell vertices come with the input (OpenIFS's
  native reduced Gaussian grid, `g235`, as XIOS writes it). No ocean meshes (FESOM), no remapping, no GRIB input.
- It doesn't check that the data is on the grid its label names (only that the label is a CMIP7
  term for the right region); the official checker does.
- One output file per rule for the whole run, unless the run file sets `output.years_per_file`:
  then one file per N years, aligned to multiples of N, written one after the other in one process.
  Splitting across jobs is left to you (`toypycmor periods` and `cmorize --years`, see the tutorial).
  Files only for monthly, daily and yearly variables, and no fixed fields: `areacella`, which the files name in
  `cell_measures`, can't be written.
- It doesn't check that an experiment requests a variable (no CMIP7 data request).
- Monthly atmosphere examples for one model setup, far from the hundreds of rules pycmor has.
- No orchestration: the data stays lazy (Dask), and starting a cluster is up to you.
- It does not replace the compliance checker. These are early, cheap checks, not the authority.
- CMIP7 only.

## How it compares with pycmor

This is my reading of pycmor's branch `feat/cmip7-awiesm3-veg-hr` as of December 2026. It may be
out of date or wrong in places; corrections are welcome (open an issue).

| | pycmor | toypycmor |
|---|---|---|
| **Pipeline** | An ordered list of dotted step names, each `step(data, rule_spec) -> data`. | The same: an ordered list the user writes. Each step also declares `requires`, `provides` and `invalidates`. |
| **Validating a pipeline** | The config is checked for being well-formed; checking that a pipeline makes sense is an open `FIXME` in `core/validate.py`. | The step list is checked against the steps' declarations before any data is read, then each step's claims are checked on the data as it runs; a mistake names the step. |
| **Compliance checking** | The compliance checker, run after the file is saved, if the rule asks for it. | Named checks in-process, before and after each step, plus a check of the written file. The compliance checker stays the authority. |
| **Expectations about the input** | Checked inside the model-specific transform (for example the expected units). | Input checks that stop the run. A units hint fills in missing units and never overwrites what the file says. |
| **Execution** | By default, steps run as Prefect tasks on a Dask cluster; cluster handling lives in the core. | Lazy Dask arrays in your own process or cluster, no orchestration. Chunk hints in `diagnose`. |
| **Model-specific code** | Inside the core package (FESOM, AWI-ESM3 LR); the plugin mechanism adds CLI commands. | A step is a `module:function` that can live outside the core, like `examples/awiesm3`. |
| **Scale** | In production: hundreds of rules, several models. | Five rules from AWI's plus a test rule (and 29 converted from pycmor, run by hand), one model, a regular and a native grid. |

What looks most useful to carry over, one piece at a time, is a compliance-style check that runs
on any dataset, and steps that declare what they need and provide. Neither needs a rewrite. The
reasoning, including what did not work in an earlier version, is in [DESIGN.md](DESIGN.md). Every run file and
rule set key, check and built-in step is listed in [docs/reference.md](docs/reference.md).

The 30 AWI-ESM3 LR `core_atm` rules from pycmor were converted and run through toypycmor on
synthetic data: 29 run, and their values match pycmor's formulas written out in the script (one
has no input files). The script is run by hand, not in CI, and needs a pycmor checkout. pycmor itself was not run, and random input can't show time-axis or
real-file problems (time values stamped at the end of their month, fixed later in #9, went through it unnoticed). The
details and the limits are in [examples/pycmor-core-atm](examples/pycmor-core-atm/README.md).

## Setup

```sh
uv sync
uv run esgvoc use cmip7@2.5.11 universe@3.4.12   # the pinned vocabulary databases (40 MB, once)
uv run pytest
```

esgvoc keeps the database under `~/.local/share/esgvoc`; set `ESGVOC_HOME` to put it elsewhere.
toypycmor refuses to write with another cmip7 database version. It doesn't read the universe
database itself; the official checker in the tests does, to look up registered grids.

## Try it

New here? [docs/getting-started.md](docs/getting-started.md) builds one rule from nothing and
shows what toypycmor says after each change.

The AWI-ESM3 examples are in `examples/awiesm3/`: a run file, a rule set with four rules, the model step
`awiesm3.steps:xios_time` and a units table. [docs/tutorial.md](docs/tutorial.md) walks through
them with synthetic data:

```sh
uv run python examples/awiesm3/make_demo_input.py
cd examples/awiesm3
uv run toypycmor diagnose run.yaml rsut
uv run toypycmor cmorize run.yaml        # the rules the run file selects: tas, rsut, ta
```

## Licence

MIT, see [LICENSE](LICENSE). The vendored CMIP7 CMOR tables in `src/toypycmor/data/` keep their
own licence.
