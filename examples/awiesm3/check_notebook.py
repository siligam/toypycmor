"""Run the tutorial notebook again and compare its outputs with the stored ones.

The notebook is stored with its outputs so that it reads on GitHub, which means the outputs go stale
when the code changes and nobody runs it again. This runs it in a scratch copy of the repository
(the notebook writes demo/ next to itself) and compares the text of every code cell's output with
what is stored, after masking what changes on every run: timestamps, tracking ids, the version
date in the output path, step timings and the ids in xarray's HTML. Every difference is printed.

    uv run --with nbclient --with ipykernel python examples/awiesm3/check_notebook.py
    uv run --with nbclient --with ipykernel python examples/awiesm3/check_notebook.py --update

``--update`` writes the fresh run back into tutorial.ipynb when its outputs differ. Either way
the run must have no error cell and no scratch or home path in its outputs.
"""

import argparse
import difflib
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import nbformat
from nbclient import NotebookClient

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NOTEBOOK = HERE / "tutorial.ipynb"
IGNORE = shutil.ignore_patterns("demo", ".ipynb_checkpoints", "__pycache__")
MASKS = [
    (re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z?"), "<time>"),
    (re.compile(r"hdl:21\.14107/[0-9a-f-]{36}"), "hdl:<tracking id>"),
    (re.compile(r"/v\d{8}/"), "/v<date>/"),
    (re.compile(r"\[\d+(\.\d+)? (ms|s)\]"), "[<duration>]"),
]


def outputs(cell: Any) -> str:
    """A code cell's outputs as text: our own HTML tables as HTML, xarray's as its text form."""
    parts = []
    stream = None
    for out in cell.get("outputs", []):
        kind = out["output_type"]
        if kind == "stream" and out["name"] == stream:
            parts[-1] += out["text"]  # one print can arrive in pieces; nbconvert joins them
            continue
        stream = out["name"] if kind == "stream" else None
        if kind == "stream":
            parts.append(f"[{out['name']}]\n{out['text']}")
        elif kind == "error":
            parts.append(f"[error] {out['ename']}: {out['evalue']}")
        else:
            data = out.get("data", {})
            html = data.get("text/html", "")
            use_html = html and "xr-wrap" not in html
            parts.append(f"[{kind}]\n{html if use_html else data.get('text/plain', '')}")
    text = "\n".join(p if p.endswith("\n") else p + "\n" for p in parts)
    for pattern, replacement in MASKS:
        text = pattern.sub(replacement, text)
    return text


def run(notebook: Any) -> Any:
    """The notebook executed in a scratch copy of examples/awiesm3 and tests/."""
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch) / "examples" / "awiesm3"
        shutil.copytree(HERE, work, ignore=IGNORE)
        shutil.copytree(ROOT / "tests", Path(scratch) / "tests", ignore=IGNORE)
        executed = nbformat.from_dict(notebook)
        NotebookClient(
            executed,
            timeout=600,
            kernel_name="python3",
            allow_errors=True,  # problems_in names the cell; a traceback here would not
            resources={"metadata": {"path": work}},
        ).execute()
        return executed


def problems_in(notebook: Any) -> list[str]:
    found = []
    for i, cell in enumerate(notebook.cells):
        if cell.cell_type != "code":
            continue
        text = outputs(cell)
        if "[error]" in text:
            found.append(f"cell {i}: {text.strip().splitlines()[-1]}")
        if re.search(r"/tmp/|/home/", text):
            found.append(f"cell {i}: a scratch or home path in the output")
    return found


def differences(stored: Any, fresh: Any) -> list[str]:
    lines = []
    for i, (old, new) in enumerate(zip(stored.cells, fresh.cells, strict=True)):
        if old.cell_type != "code" or outputs(old) == outputs(new):
            continue
        lines.append(f"cell {i}: {old.source.splitlines()[0] if old.source else ''}")
        diff = difflib.unified_diff(
            outputs(old).splitlines(), outputs(new).splitlines(), "stored", "fresh", lineterm=""
        )
        lines += [f"    {line}" for line in diff]
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--update", action="store_true", help="write the fresh run back")
    args = parser.parse_args()

    stored = nbformat.read(NOTEBOOK, as_version=4)
    fresh = run(stored)
    problems = problems_in(fresh)
    if problems:
        print("The notebook doesn't run cleanly:", *problems, sep="\n  ")
        return 1
    diff = differences(stored, fresh)
    if args.update:
        if diff:  # a run that only moves timestamps isn't worth a commit
            nbformat.write(fresh, NOTEBOOK)
        print(
            f"{NOTEBOOK.relative_to(ROOT)}: {'written' if diff else 'outputs current, unchanged'}"
        )
        return 0
    if diff:
        print("The stored outputs are out of date:", *diff, sep="\n")
        print("\nRun it again with --update and commit tutorial.ipynb.")
        return 1
    print("The notebook's stored outputs are current.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
