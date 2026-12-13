# toypycmor

A small prototype of an architecture for CMORization: a contract says what the output must look
like, steps say what they need and what they provide, and the data is checked before and after
every step. Input for the joint AWI/DKRZ pycmor talks in February 2027, not a pycmor replacement.

See [DESIGN.md](DESIGN.md).

## Setup

```sh
uv sync
uv run esgvoc use cmip7@2.5.11   # the pinned CMIP7 vocabulary database (18 MB, once)
uv run pytest
```

esgvoc keeps the database under `~/.local/share/esgvoc`; set `ESGVOC_HOME` to put it elsewhere.
toypycmor refuses to write with any other database version.

The AWI-ESM3 examples are in `examples/awiesm3/`: a run file, four rules, the model step
`awiesm3.steps:xios_time` and a units table. [docs/tutorial.md](docs/tutorial.md) walks through
them with synthetic data:

```sh
uv run python examples/awiesm3/make_demo_input.py
cd examples/awiesm3
uv run toypycmor diagnose run.toml rules/rsut.toml
uv run toypycmor cmorize run.toml rules/tas.toml rules/rsut.toml rules/ta.toml
```
