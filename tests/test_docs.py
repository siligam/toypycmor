"""The docs name things that exist: links, repository paths, code, and YAML the loader accepts.

Every tracked Markdown file is read. What is checked, and what is left alone on purpose:

- Relative links must point at a file or folder.
- A path in backticks is checked when its first part is a top-level entry of the repository
  (``src/``, ``tests/``, ``DESIGN.md``), of ``src/toypycmor/`` (``steps/builtin.py``) or next to
  the Markdown file. Other paths name files elsewhere (pycmor's rules, esm-tools'
  ``finished_config.yaml``, the tutorial's output) and are not checked. The "Where to look" table
  in AGENTS.md is stricter: every file it names must exist.
- ``toypycmor.x.y`` in backticks must import; ``name()`` in backticks must be defined somewhere in
  ``src/``, ``tests/`` or ``examples/`` (``xr.``, ``np.`` and other libraries are not checked).
- Python blocks must parse, and their ``from toypycmor... import`` names must exist.
- YAML blocks must parse with the strict reader. A block fenced as ``yaml wrong-on-purpose``
  shows a mistake and is only parsed; any other block with ``identity`` is loaded as a run
  file, any other mapping as (part of) a rule set, on top of the AWI-ESM3
  example rule set so that it can use its grid, file name template and fragments. The rules a
  block shows then get what ``diagnose`` checks before reading data: the table entry, the step
  list (a rule without steps is a draft, and fine), and the vocabularies (region and frequency
  of the compound name).
"""

import ast
import builtins
import importlib
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from toypycmor import cv
from toypycmor.pipeline import validate
from toypycmor.rules import Rule, load_rule_set, load_run
from toypycmor.rules.yamlio import StrictLoader, read_yaml

ROOT = Path(__file__).parents[1]
EXAMPLE = ROOT / "examples" / "awiesm3"
PACKAGE = ROOT / "src" / "toypycmor"
FENCE = re.compile(r"^```(\w*)[^\n]*\n(.*?)^```", re.S | re.M)
LIBRARIES = ("xr.", "np.", "pd.", "ds.pycmor.", "yaml.", "dask.")
RULE_SET_KEYS = {"grid", "input_pattern", "fragments", "rules"}


def _markdown() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return sorted(ROOT / line for line in out.stdout.split())


DOCS = _markdown()
TOP_LEVEL = {p.relative_to(ROOT).parts[0] for p in DOCS} | {
    p.name for p in ROOT.iterdir() if not p.name.startswith(".")
}


def _ids(paths: list[Path]) -> list[str]:
    return [p.relative_to(ROOT).as_posix() for p in paths]


def _prose(text: str) -> str:
    return FENCE.sub("", text)


def _blocks(language: str, *, wrong: bool = False) -> list[tuple[str, int, str]]:
    """Blocks in ``language``; with ``wrong``, those fenced as ``wrong-on-purpose`` instead."""
    found = []
    for doc in DOCS:
        text = doc.read_text()
        for m in FENCE.finditer(text):
            on_purpose = "wrong-on-purpose" in m.group(0).split("\n")[0]
            if m.group(1) == language and on_purpose == wrong:
                line = text.count("\n", 0, m.start()) + 1
                found.append((doc.relative_to(ROOT).as_posix(), line, m.group(2)))
    return found


def _definitions() -> set[str]:
    names: set[str] = set(dir(builtins))  # `sum(factor * input)` is a formula
    for folder in ("src", "tests", "examples"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.FunctionDef | ast.ClassDef):
                    names.add(node.name)
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    names.add(node.target.id)  # dataclass fields such as Check.applies
    return names


@pytest.mark.parametrize("doc", DOCS, ids=_ids(DOCS))
def test_relative_links_exist(doc):
    missing = [
        target
        for target in re.findall(r"\]\(([^)#\s]+)", _prose(doc.read_text()))
        if "://" not in target and not (doc.parent / target).exists()
    ]
    assert not missing, f"{doc.name}: links to missing files {missing}"


@pytest.mark.parametrize("doc", DOCS, ids=_ids(DOCS))
def test_repository_paths_exist(doc):
    missing = []
    for token in sorted(set(re.findall(r"`([^`\s]+)`", _prose(doc.read_text())))):
        if not re.fullmatch(r"[\w.\-/]+", token) or ("/" not in token and "." not in token):
            continue
        first = token.split("/")[0]
        if first in TOP_LEVEL:
            base = ROOT
        elif (doc.parent / first).exists():
            base = doc.parent
        elif (PACKAGE / first).exists():
            base = PACKAGE  # `steps/builtin.py`, as AGENTS.md and DESIGN.md write them
        else:
            continue  # a file outside this repository
        if not (base / token).exists():
            missing.append(token)
    assert not missing, f"{doc.name}: names missing paths {missing}"


def test_where_to_look_names_files_that_exist():
    text = (ROOT / "AGENTS.md").read_text()
    table = text.split("## Where to look", 1)[1].split("\n## ", 1)[0]
    names = re.findall(r"`([\w./\-*]+\.(?:py|md|ya?ml))`", table)
    assert len(names) > 20
    missing = [
        n for n in sorted(set(names)) if not any(sorted(base.glob(n)) for base in (ROOT, PACKAGE))
    ]
    assert not missing, f"AGENTS.md, Where to look: no such files {missing}"


@pytest.mark.parametrize("doc", DOCS, ids=_ids(DOCS))
def test_code_names_exist(doc):
    defined = _definitions()
    missing = []
    for token in sorted(set(re.findall(r"`([^`\n]+)`", _prose(doc.read_text())))):
        call = re.fullmatch(r"([A-Za-z_][\w.]*)\(.*\)", token)
        if call and not call.group(1).startswith(LIBRARIES):
            if call.group(1).split(".")[-1] not in defined:
                missing.append(token)
        elif re.fullmatch(r"toypycmor(\.\w+)+", token) and not _resolves(token):
            missing.append(token)
    assert not missing, f"{doc.name}: names code that doesn't exist {missing}"


def _resolves(dotted: str) -> bool:
    parts = dotted.split(".")
    for cut in range(len(parts), 0, -1):
        try:
            found: Any = importlib.import_module(".".join(parts[:cut]))
        except ImportError:
            continue
        for attr in parts[cut:]:
            if not hasattr(found, attr):
                return False
            found = getattr(found, attr)
        return True
    return False


PYTHON = _blocks("python")


@pytest.mark.parametrize("where, line, code", PYTHON, ids=[f"{w}:{n}" for w, n, _ in PYTHON])
def test_python_blocks_parse_and_import_what_exists(where, line, code):
    tree = ast.parse(code, filename=f"{where}:{line}")
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("toypycmor"):
            module = importlib.import_module(node.module or "")
            missing = [a.name for a in node.names if not hasattr(module, a.name)]
            assert not missing, f"{where}:{line}: {node.module} has no {missing}"


YAML = _blocks("yaml")
WRONG = _blocks("yaml", wrong=True)


@pytest.mark.parametrize("where, line, text", WRONG, ids=[f"{w}:{n}" for w, n, _ in WRONG])
def test_yaml_blocks_wrong_on_purpose_still_parse(where, line, text):
    assert isinstance(yaml.load(text, Loader=StrictLoader), dict)


@pytest.mark.parametrize("where, line, text", YAML, ids=[f"{w}:{n}" for w, n, _ in YAML])
def test_yaml_blocks_load(where, line, text, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(EXAMPLE))  # awiesm3.steps and awiesm3.units
    value = yaml.load(text, Loader=StrictLoader)
    if not isinstance(value, dict):
        return  # a piece of a step list: parsing is all there is to check
    if "identity" in value:
        (tmp_path / "rules.yaml").write_text((EXAMPLE / "rules.yaml").read_text())
        (tmp_path / "run.yaml").write_text(text)
        run = load_run(tmp_path / "run.yaml")
        _validate(run.rules.values())
        return
    if all(isinstance(v, dict) and "compound_name" in v for v in value.values()):
        value = {"rules": value}  # the rules alone, as the README shows one
    unknown = sorted(set(value) - RULE_SET_KEYS)
    assert not unknown, f"{where}:{line}: neither a run file nor a rule set ({unknown})"
    merged = {**read_yaml(EXAMPLE / "rules.yaml"), **value}
    (tmp_path / "rules.yaml").write_text(yaml.safe_dump(merged, sort_keys=False))
    rule_set = load_rule_set(tmp_path / "rules.yaml")
    _validate(rule_set.rules[name] for name in value.get("rules", {}))


def _validate(rules) -> None:
    """What diagnose checks before reading data: table entry, step list, vocabularies."""
    run = load_run(EXAMPLE / "run.yaml")  # identity and accumulation period of the example
    for rule in rules:
        assert isinstance(rule, Rule)
        contract = rule.contract(run.identity, run.model)
        validate(contract, rule.steps, draft=not rule.steps)
        problems = cv.check_contract(contract)  # region, frequency: the vocabularies know them
        assert not problems, f"rule {rule.name!r}: {problems}"


def test_the_checks_see_something():
    """Guards against a regex that silently matches nothing."""
    assert len(DOCS) >= 7
    assert len(PYTHON) >= 4
    assert len(YAML) >= 6
    assert {"src", "tests", "examples", "DESIGN.md"} <= TOP_LEVEL
