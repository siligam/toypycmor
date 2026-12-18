"""Run pycmor's AWI-ESM3 LR ``core_atm`` rules through toypycmor, on synthetic data.

    uv run python examples/pycmor-core-atm/pycmor_core_atm.py core_atm.yaml work/

``core_atm.yaml`` is pycmor's ``awi-esm3-lr-variables/core_atm/cmip7_awiesm3-lr_core_atm.yaml``
(branch ``feat/cmip7-awiesm3-veg-hr``). The script

1. converts the rules to one toypycmor rule set (``work/rules.yaml``) and a run file,
2. writes synthetic XIOS input files for every variable the rules read (random numbers),
3. runs ``toypycmor cmorize`` on each rule,
4. compares each output with pycmor's arithmetic (``coefficient * input``, summed over terms).

The conversion is a heuristic, not a translation of pycmor's pipelines: a coefficient of
``k / 3600`` is read as an accumulated field (``deaccumulate``, with a factor ``k``), ``k = ±1000``
as water density (``scale_by``), and ``1 / 9.80665`` as gravity (``scale_by``). Rules without
input files (``lr_fx``) are skipped. See README.md for what it showed.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import xarray as xr
import yaml

HERE = Path(__file__).resolve().parent
AWIESM3 = HERE.parent / "awiesm3"
sys.path.insert(0, str(HERE.parents[1] / "tests"))

from conftest import XIOS_PLEV_HPA, write_xios  # noqa: E402  # ty: ignore[import-not-found]

TEMPLATE = r"atm_remapped_1m_{variable}_1m_\d{4}-\d{4}\.nc$"
GRID = {"label": "g271", "description": "OpenIFS TCO95 interpolated by XIOS to 400 x 192 points"}
_NUMBER = re.compile(r"[-+]?[0-9.]+(?:[eE][-+]?[0-9]+)?")
_PLAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_. -]*")


def y(text: str) -> str:
    """A YAML scalar: plain when that reads as the same text, else in single quotes."""
    words = {"true", "false", "null", "yes", "no", "on", "off"}
    if _PLAIN.fullmatch(text) and not _NUMBER.fullmatch(text) and text.lower() not in words:
        return text
    return "'" + text.replace("'", "''") + "'"


def _stem(pattern: str) -> str:
    """The file-name stem a pycmor input pattern matches: ``atm_remapped_1m_2t_1m``."""
    return pattern.replace("\\-", "-").split(r"_\d{4}")[0]


def _terms(rule: dict) -> list[dict]:
    if "lr_terms" in rule:
        return rule["lr_terms"]
    return [
        {
            "variable": rule["model_variable"],
            "units": rule["expected_units"],
            "coefficient": rule["lr_scale"],
            "pattern": rule["lr_input"]["pattern"],
        }
    ]


def _inputs(terms: list[dict]) -> list[str]:
    """The ``inputs:`` lines: ``name: units``, and a pattern only where the template differs."""
    entries = []
    for t in terms:
        pattern = t["pattern"].replace("\\-", "-")
        own = pattern != TEMPLATE.replace("{variable}", re.escape(t["variable"]))
        if own:
            entries.append((y(t["variable"]), f"{{units: {y(t['units'])}, pattern: {y(pattern)}}}"))
        else:
            entries.append((y(t["variable"]), y(t["units"])))
    if all("pattern" not in value for _, value in entries):
        return ["    inputs: {" + ", ".join(f"{k}: {v}" for k, v in entries) + "}"]
    return ["    inputs:"] + [f"      {k}: {v}" for k, v in entries]


def convert(rule: dict) -> str:
    """One entry of the rule set's ``rules:`` for one pycmor rule."""
    terms = _terms(rule)
    plain = "lr_terms" not in rule
    coefficients = [t["coefficient"] for t in terms]
    factors = [c * 3600 for c in coefficients]
    # An accumulated field: every coefficient is a whole number divided by 3600 (and not 1).
    accumulated = all(abs(f - round(f)) < 1e-9 and round(f) != 0 for f in factors) and any(
        abs(c) < 1 for c in coefficients
    )
    density = accumulated and all(abs(abs(f) - 1000) < 1e-9 for f in factors)
    gravity = plain and abs(rule["lr_scale"] - 1 / 9.80665) < 1e-9
    if accumulated:
        factors = [round(f) / (1000 if density else 1) for f in factors]
    else:
        factors = coefficients

    steps = []
    if (len(terms) == 1 and factors[0] == 1) or (plain and not accumulated):
        steps += ["awiesm3.steps:xios_time", "rename_to_output"]
    else:
        listed = ", ".join(
            f"{y(t['variable'])}: {f:g}" for t, f in zip(terms, factors, strict=True)
        )
        steps += [f"linear_combination: {{{listed}}}", "awiesm3.steps:xios_time"]
    if accumulated:
        steps.append("deaccumulate")
    if gravity:
        steps.append(
            "scale_by: {divide_by: 9.80665 m s-2}   # standard gravity: geopotential to height"
        )
    if density:
        steps.append("scale_by: {multiply_by: 1000 kg m-3}   # water density: m of water to kg m-2")
    if (
        not plain
        or accumulated
        or rule["expected_units"] != rule["lr_units"]
        or rule["lr_scale"] != 1
    ):
        steps.append("convert_units")
    if "-p19-" in rule["compound_name"]:
        steps.append("select_pressure_levels")
    steps.append("{use: finish}")
    head = f"  {rule['name']}:   # pycmor {rule['pipelines'][0]}, lr_scale={rule.get('lr_scale')}"
    return "\n".join(
        [
            head,
            f"    compound_name: {rule['compound_name']}",
            *_inputs(terms),
            "    steps:",
            *(f"      - {step}" for step in steps),
        ]
    )


def rule_set_text(rules: list[dict]) -> str:
    """The whole rule set: grid, file-name template, the ``finish`` fragment and the rules."""
    finish = [
        "set_time_bounds", "set_time_midpoint", "set_spatial_bounds",
        "set_scalar_coordinates", "set_coordinate_attributes", "set_variable_attributes",
    ]  # fmt: skip
    head = [
        "# Converted from pycmor's core_atm rules by pycmor_core_atm.py.",
        f"grid: {{label: {GRID['label']}, description: {y(GRID['description'])}}}",
        f"input_pattern: {y(TEMPLATE)}",
        "fragments:",
        "  finish:",
        *(f"    - {name}" for name in finish),
        "rules:",
    ]
    return "\n".join(head + [convert(r) for r in rules]) + "\n"


def write_inputs(rules: list[dict], outdata: Path) -> int:
    """Synthetic XIOS files for every input the rules name (2000-2001, monthly)."""
    stems = {}
    for rule in rules:
        if rule["pipelines"] == ["lr_fx"]:
            continue
        for t in _terms(rule):
            stems[_stem(t["pattern"])] = (
                t["variable"],
                t["units"],
                "-p19-" in rule["compound_name"],
            )
    outdata.mkdir(parents=True, exist_ok=True)
    for stem, (variable, units, levels) in stems.items():
        write_xios(
            outdata, stem, {variable: units}, range(2000, 2002),
            levels=XIOS_PLEV_HPA if levels else None,
        )  # fmt: skip
    return len(stems)


def _open(directory: Path, glob: str) -> xr.Dataset:
    files = sorted(directory.glob(glob))
    return xr.open_mfdataset(files, decode_times=False, combine="by_coords")


def compare(rule: dict, work: Path) -> str:
    """``OK`` if the output equals pycmor's ``sum(coefficient * input)`` (on the kept levels)."""
    name = rule["name"]
    outputs = list((work / "cmorized").glob(f"**/{name}/**/{name}_*.nc"))
    if not outputs:
        return "no output"
    got = xr.open_mfdataset(sorted(outputs), decode_times=False, combine="by_coords")
    expected = 0
    for t in _terms(rule):
        raw = _open(work / "outdata", _stem(t["pattern"]) + "_*.nc")[t["variable"]]
        plev = [d for d in raw.dims if "press" in str(d) or "plev" in str(d)]
        if plev:
            values = raw[plev[0]].values
            raw = raw.assign_coords({plev[0]: values * 100 if values.max() < 2000 else values})
            raw = raw.rename({plev[0]: "plev"}).sel(plev=got["plev"].values, method="nearest")
        expected = expected + t["coefficient"] * raw.values.astype("f8")
    ok = np.allclose(got[name].values.astype("f8"), expected, rtol=1e-5, atol=1e-12)
    return "OK" if ok else "DIFFERENT"


def main(yaml_path: Path, work: Path) -> int:
    rules = yaml.safe_load(yaml_path.read_text())["rules"]
    work.mkdir(parents=True, exist_ok=True)
    shutil.copytree(AWIESM3 / "awiesm3", work / "awiesm3", dirs_exist_ok=True)
    run = (AWIESM3 / "run.yaml").read_text().replace("demo/outdata", "outdata")
    run = run.replace("demo/cmorized", "cmorized")
    (work / "run.yaml").write_text(
        "".join(ln for ln in run.splitlines(True) if "select:" not in ln)
    )

    skipped = [r["name"] for r in rules if r["pipelines"] == ["lr_fx"]]
    todo = [r for r in rules if r["name"] not in skipped]
    (work / "rules.yaml").write_text(rule_set_text(todo))
    print(f"{len(todo)} rules converted, skipped (no input files): {', '.join(skipped) or 'none'}")
    print(f"{write_inputs(rules, work / 'outdata')} synthetic input file sets written")

    failed = 0
    for rule in todo:
        name = rule["name"]
        done = subprocess.run(
            [sys.executable, "-m", "toypycmor", "cmorize", "run.yaml", name],
            cwd=work, capture_output=True, text=True, check=False,
        )  # fmt: skip
        if done.returncode:
            reason = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else done.stderr
            print(f"{name:10} STOPPED  {reason.strip()}")
            failed += 1
        else:
            print(f"{name:10} written   numbers vs pycmor: {compare(rule, work)}")
    print(f"{len(todo) - failed} of {len(todo)} rules ran")
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
