# toypycmor

[![CI](https://github.com/siligam/toypycmor/actions/workflows/ci.yml/badge.svg)](https://github.com/siligam/toypycmor/actions/workflows/ci.yml)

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
Leave out a step, put two in the wrong order or misspell one, and the rule is refused before any
data is read, naming the step and the check that failed. That only goes as far as the
declarations: a step that provides less than it says passes this check, and is caught when the
checks run on the data after it. The order is always the one you wrote: toypycmor gives advice,
it never reorders.

## What it does today

- Rules and a run file in YAML, and named step lists ("fragments") that rules share. The rule set
  names its grid and its input file pattern once, so a rule is only what is particular to it.
- The contract from the vendored CMIP7 CMOR tables and
  [esgvoc](https://github.com/ESGF/esgf-vocab) (pinned database): terms, the required global
  attributes, file names and directories.
- Cheap named checks on metadata and small coordinate arrays (never the data variable), run before
  and after every step on the real data. Several are ported from
  [cc-plugin-wcrp](https://github.com/ESGF/cc-plugin-wcrp), which the tests also run on the example
  outputs as referee: its remaining findings are listed, each with its reason.
- `diagnose`: every stage of a run reported in one pass, without writing anything: the rule, the
  vocabularies, the inputs, and the steps on lazy data. It names steps that did nothing, suggests
  a move when a run stops, and gives hints on how input chunks map to output chunks.
- The output file is reopened from disk and checked again before it is put in place, values
  included: no infinite values, no empty time steps, and a range and mean to look at.
- An optional comparison of the run file's accumulation period with the run's esm-tools
  `finished_config.yaml`.
- Four AWI-ESM3 LR examples (`tas`, `tas` from daily data, `rsut`, `ta`), run on synthetic data
  and on real AWI-ESM3 output.

## What it does not do

- Regular grids only. No unstructured grids (FESOM) and no GRIB input.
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
| **Execution** | Steps run as Prefect tasks on a Dask cluster; cluster handling lives in the core. | Lazy Dask arrays in your own process or cluster, no orchestration. Chunk hints in `diagnose`. |
| **Model-specific code** | Inside the core package (FESOM, AWI-ESM3 LR); the plugin mechanism adds CLI commands. | A step is a `module:function` that can live outside the core, like `examples/awiesm3`. |
| **Scale** | In production: hundreds of rules, several models. | Four rules, one model, one grid type. |

What looks most useful to carry over, one piece at a time, is a compliance-style check that runs
on any dataset, and steps that declare what they need and provide. Neither needs a rewrite. The
reasoning, including what did not work in an earlier version, is in [DESIGN.md](DESIGN.md). Every run file and
rule set key, check and built-in step is listed in [docs/reference.md](docs/reference.md).

The 30 AWI-ESM3 LR `core_atm` rules from pycmor were converted and run through toypycmor on
synthetic data: 29 run, and their values match pycmor's formulas written out in the test (one
has no input files). pycmor itself was not run, and random input can't show time-axis or
real-file problems (time values stamped at the end of their month, fixed later in #9, went through it unnoticed). The
details and the limits are in [examples/pycmor-core-atm](examples/pycmor-core-atm/README.md).

## Setup

```sh
uv sync
uv run esgvoc use cmip7@2.5.11 universe@3.4.12   # the pinned vocabulary databases (40 MB, once)
uv run pytest
```

esgvoc keeps the database under `~/.local/share/esgvoc`; set `ESGVOC_HOME` to put it elsewhere.
toypycmor refuses to write with any other database version.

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
