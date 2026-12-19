"""Sample output in the docs is what the commands print today.

A sample block is checked when a comment right before it names the command::

    <!-- output of: diagnose run.yaml rsut -->
    <!-- output of: diagnose run.yaml rsut; without demo/outdata/<a file> -->
    <!-- output of: diagnose run.yaml ts; with the rule above -->

The command runs in a scratch copy of examples/awiesm3 with the demo input. ``without`` removes
a file first; ``with the rule above`` adds the rules of the last YAML block before the comment
to the example rule set, so the reader sees exactly the rule that runs. The output, stdout then
stderr, must match the block. In the block, a line that is only ``...`` stands for any number
of lines, ``...`` inside a line for any text, and step timings (``[2 ms]``) and the version
date (``v20261218``) may differ.
"""

import difflib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from toypycmor.cli import main

ROOT = Path(__file__).parents[1]
DOCS = [ROOT / "docs" / "getting-started.md", ROOT / "docs" / "tutorial.md", ROOT / "README.md"]
SAMPLE = re.compile(r"^<!-- output of: (.+?) -->\n```\n(.*?)^```", re.S | re.M)
YAML_BLOCK = re.compile(r"^```yaml[^\n]*\n(.*?)^```", re.S | re.M)
TOKEN = re.compile(r"(\.\.\.|\[\d+ ms\]|v\d{8})")


def _samples() -> list[tuple[str, int, str, str, str]]:
    """Where, line, command, sample, and the YAML block above it (``""`` when not used)."""
    found = []
    for doc in DOCS:
        text = doc.read_text()
        for m in SAMPLE.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            rules = ""
            if "with the rule above" in m.group(1):
                rules = [b.group(1) for b in YAML_BLOCK.finditer(text, 0, m.start())][-1]
            where = doc.relative_to(ROOT).as_posix()
            found.append((where, line, m.group(1), m.group(2), rules))
    return found


SAMPLES = _samples()


def pattern(sample: str) -> re.Pattern[str]:
    """The sample as a regular expression over the whole output."""
    parts = []
    for line in sample.rstrip("\n").split("\n"):
        if line.strip() == "...":
            parts.append(r"(?:[^\n]*\n)*?")
            continue
        regex = ""
        for piece in TOKEN.split(line):
            if piece == "...":
                regex += r"[^\n]*?"
            elif re.fullmatch(r"\[\d+ ms\]", piece):
                regex += r"\[\d+ ms\]"
            elif re.fullmatch(r"v\d{8}", piece):
                regex += r"v\d{8}"
            else:
                regex += re.escape(piece)
        parts.append(regex + r"\n")
    return re.compile("".join(parts))


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> Path:
    """examples/awiesm3 with its demo input, written once."""
    scratch = tmp_path_factory.mktemp("samples")
    ignore = shutil.ignore_patterns("demo", ".ipynb_checkpoints", "__pycache__")
    shutil.copytree(ROOT / "examples" / "awiesm3", scratch / "examples" / "awiesm3", ignore=ignore)
    shutil.copytree(ROOT / "tests", scratch / "tests", ignore=ignore)
    here = scratch / "examples" / "awiesm3"
    subprocess.run(
        [sys.executable, "make_demo_input.py"], cwd=here, check=True, capture_output=True
    )
    return here


@pytest.mark.parametrize(
    "where, line, command, sample, rules", SAMPLES, ids=[f"{s[0]}:{s[1]}" for s in SAMPLES]
)
def test_sample_output_is_what_the_command_prints(
    where, line, command, sample, rules, demo, tmp_path, monkeypatch, capsys
):
    here = tmp_path / "examples" / "awiesm3"  # as in the repo: the samples show that path
    shutil.copytree(demo, here)
    if rules:
        assert rules.startswith("rules:\n"), f"{where}:{line}: the block above isn't rules"
        with (here / "rules.yaml").open("a") as f:  # rules: is the last section (test below)
            f.write("\n" + rules.removeprefix("rules:\n"))
    args, _, setup = command.partition(";")
    for removed in re.findall(r"without (\S+)", setup):
        (here / removed).unlink()
    monkeypatch.chdir(here)
    monkeypatch.setattr(sys, "path", list(sys.path))  # the command adds the run file's dir
    main(args.split())
    captured = capsys.readouterr()
    output = (captured.out + captured.err).rstrip("\n") + "\n"  # diagnose ends with a blank line
    if not pattern(sample).fullmatch(output):
        diff = "\n".join(
            difflib.unified_diff(
                sample.splitlines(), output.splitlines(), "docs", "now", lineterm=""
            )
        )
        pytest.fail(f"{where}:{line}: the sample of `{command}` is out of date\n{diff}")


def test_the_matching():
    assert pattern("a\n  ...\nz\n").fullmatch("a\nb\nc\nz\n")
    assert pattern("a\n...\nz\n").fullmatch("a\nz\n")
    assert pattern("x: .../file.nc\n").fullmatch("x: /tmp/some/dir/file.nc\n")
    assert pattern("1 step  [2 ms]\n").fullmatch("1 step  [17 ms]\n")
    assert pattern("p/v20261218/f\n").fullmatch("p/v20270104/f\n")
    assert not pattern("a\nz\n").fullmatch("a\nb\nz\n")  # no ... line, no extra lines
    assert not pattern("x: .../file.nc\n").fullmatch("x: a\nb/file.nc\n")  # ... stays on its line


def test_every_marker_has_its_sample():
    """A comment not right before a block would check nothing, silently."""
    markers = sum(doc.read_text().count("<!-- output of:") for doc in DOCS)
    assert markers == len(SAMPLES) >= 4


def test_rules_is_the_last_section_of_the_example_rule_set():
    """So that rules added at the end of the file land in it."""
    text = (ROOT / "examples" / "awiesm3" / "rules.yaml").read_text()
    top = [line for line in text.splitlines() if line[:1].isalpha()]
    assert top[-1] == "rules:"
