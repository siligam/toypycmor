# AGENTS.md

Prototype of a CMORization architecture: a contract says what the output must look like, steps declare what they
need and provide, and the real data is checked before and after every step. Read DESIGN.md before changing how
steps, checks or the contract work. docs/reference.md lists every key of the run file and the rule set (type,
default, what it is), and every check and built-in step: what it requires, provides and invalidates, which steps
provide or break each check, and where it is defined. Look there before searching the code.

## Where to look

Paths below are under `src/toypycmor/` unless they start with `tests/`, `docs/` or `examples/`.

| Task | Code | Tests, and what else changes with it |
|------|------|--------------------------------------|
| Add or change a built-in step | `steps/builtin.py` (function, params dataclass, the `BUILTIN` tuple) | `tests/test_steps.py`, `tests/test_order.py`; regenerate `docs/reference.md` |
| Add or change a check | `checks/output.py`, `checks/inputs.py` or `checks/file.py`; find variables with `checks/roles.py` | `tests/test_output_checks.py`, `tests/test_input_checks.py`, `tests/test_checks_on_files.py`, `tests/test_check_cost.py`; regenerate `docs/reference.md` |
| Add a model step (AWI-ESM3) | `examples/awiesm3/awiesm3/steps.py`, named `awiesm3.steps:<function>` in a rule | `tests/test_steps.py`, `tests/test_cmorize.py` |
| Add or change a run file or rule set key | `rules/model.py` (the dataclasses), `rules/load.py` (the loader; its docstring shows the format), `schema.py` (types) | `tests/test_rules.py`, `tests/test_schema.py`; regenerate `docs/reference.md`; `docs/tutorial.md`, `examples/awiesm3/*.yaml` |
| Fragments (`use: name`) | `rules/load.py` | `tests/test_fragments.py` |
| Step list validation, advice, suggested moves | `pipeline.py` | `tests/test_pipeline.py`, `tests/test_order.py`, `tests/test_fragments.py` |
| Running steps, checks between steps, the step record | `run.py`, `accessor.py` (`ds.cmor`) | `tests/test_run.py` |
| Finding, opening and merging input files; gap check | `sources.py`, `infer_freq.py`, `timeaxis.py` | `tests/test_sources.py`, `tests/test_infer_freq.py` |
| Units: parsing, conversion, the model's units table | `units.py`, `examples/awiesm3/awiesm3/units.py` | `tests/test_units.py` |
| What the CMOR tables say about a variable | `contract/variable.py`, `contract/compound.py`, `data/` (vendored, don't edit) | `tests/test_contract.py`, `tests/test_vendored_tables.py` |
| Vocabularies, file names, directories, global attributes | `cv.py` (the only esgvoc import) | `tests/test_cv.py`, `tests/test_write.py` |
| Writing the file, chunking | `write.py`, `memory.py` | `tests/test_write.py`, `tests/test_memory.py`, `tests/test_official_checker.py` |
| What the official CMIP7 checker says about the outputs | `tests/test_official_checker.py` (`KNOWN`) | fix the cause and remove the entry; add one only with its reason |
| `diagnose` report (text and `--json`), command line | `diagnose.py` (`Diagnosis.as_dict`), `cli.py` | `tests/test_diagnose.py`; the samples in `docs/getting-started.md` and `docs/tutorial.md` (`tests/test_doc_samples.py`) and the commands in CI; the notebook (`examples/awiesm3/check_notebook.py --update`) |
| Accumulation period against esm-tools | `esmtools.py` | `tests/test_esmtools.py` |
| Change an error message | where it is raised | grep `tests/` for the old text: tests match on messages; `docs/tutorial.md` has a table of them |
| Test data | `tests/conftest.py` (contracts and matching datasets) | |

## Commands

```sh
uv sync
uv run esgvoc use cmip7@2.5.11 universe@3.4.12  # once per machine: the pinned vocabulary databases
uv run pytest                                  # everything, about 15 seconds
uv run pytest tests/test_steps.py -k deaccumulate
uv run pre-commit run --all-files              # ruff check, ruff format --check, ty (notebook included)
cd examples/awiesm3 && uv run python make_demo_input.py && uv run toypycmor diagnose --json run.yaml rsut
```

`diagnose --json` gives the whole report as data (stages, findings, inputs, steps that ran, chunk hints): use it to
see what a rule does with real input instead of reading the text output.

CI (`.github/workflows/ci.yml`) runs the same checks and the tests. Run `uv run pre-commit install` once per clone and NEVER commit with `--no-verify`.

## Code

- ALWAYS declare a new step with `@step(requires=..., provides=..., invalidates=...)` in `src/toypycmor/steps/` and
  a new check with `@check("<name>")` in `src/toypycmor/checks/`. Its docstring's first line is its description.
- A new run file or rule set key gets a docstring under its field in `rules/load.py`; the reference shows it.
- After adding or changing a key, a check or a step, regenerate the reference with
  `uv run python -m toypycmor.reference > docs/reference.md` (`tests/test_reference.py` fails until you do).
  NEVER edit docs/reference.md by hand.
- NEVER put model code on `sys.path` (not in the CLI, not in tests): a model's steps are an installed package,
  like `examples/awiesm3` (a uv workspace member, installed by `uv sync`). The one exception: the tutorial notebook
  puts its own folder on the path for `notebook_helpers`, which also holds the (installed anyway) `awiesm3`.
- NEVER add automatic step ordering or run steps in parallel. The step list is the one the user wrote (DESIGN.md,
  "Not in scope"); advice and suggested moves are fine.
- When `tests/test_order.py` fails, a step's declarations are missing something: fix the declarations, never the
  test.
- ALWAYS find variables by role in checks, never by output name.
- ALWAYS sort what you iterate over (sets, keys), so results don't depend on the hash seed.
- Raise the module's own error class (`StepError`, `WriteError`, `InputError`, ...), not a bare exception.
- NEVER port domain code from pycmor. Call it, or compare against it in a test.
- NEVER edit the vendored tables in `src/toypycmor/data/`; they are checksummed. A new tag means new checksums in
  `tests/test_vendored_tables.py` and an update of `data/README.md`.
- Versions are pinned in DESIGN.md ("Pinned versions"). toypycmor refuses to write with another cmip7 database
  version (the universe version is only checked by a test).

## Tests

- ALWAYS build test data with the helpers in `tests/conftest.py` (`cmorized(contract)`, `xios_tas()`, the
  `*_contract()` builders) instead of new ad hoc datasets.
- Warnings are errors (`filterwarnings = ["error"]`): fix the cause, don't filter the warning.
- A bug fix comes with a regression test.
- NEVER add an entry to `KNOWN` in `tests/test_official_checker.py` to make a new finding of the official checker
  go away without saying why it can't be fixed now; remove entries the outputs no longer trigger.

## Tutorial notebook

- `examples/awiesm3/tutorial.ipynb` is stored with its outputs, so it reads on GitHub, and CI fails when they are
  out of date. After changing the notebook, or anything it shows, run
  `uv run --with nbclient --with ipykernel python examples/awiesm3/check_notebook.py --update` and commit the
  notebook. The script runs it in a scratch copy, refuses error cells and scratch or home paths in the outputs,
  and leaves the file alone when only timestamps and ids would change. Without `--update` it prints what is stale.
- The overview diagram is a cell attachment and `tutorial-overview.svg` is its source. After editing the SVG, embed
  it again so the attachment equals the file, then run `check_notebook.py --update`.

## Writing

- Commit messages, docs and comments: short plain prose for readers who haven't seen our conversation. No
  "generated by" or Co-Authored-By lines.
- Keep plans, notes and talk preparation out of the repo.
- `tests/test_docs.py` checks the Markdown files: links, repository paths and code names in backticks, Python
  blocks, and YAML blocks through the loader and validation. When it fails after a rename or a change to the
  rule format, fix the docs, not the test. Paths outside the repo (pycmor, esm-tools) are not checked.
- `tests/test_doc_samples.py` runs the command named in `<!-- output of: ... -->` before a sample block in
  `docs/getting-started.md`, the tutorial or README and compares its output (`...` skips lines or text; timings and version dates may differ).
  When it fails, copy the new output into the doc. A new sample of command output gets such a comment.
  `; with the rule above` adds the rules of the YAML block above to the example rule set first. A YAML block that
  shows a mistake is fenced as `yaml wrong-on-purpose`, so `tests/test_docs.py` only parses it.
