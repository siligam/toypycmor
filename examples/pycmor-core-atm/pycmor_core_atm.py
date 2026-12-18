"""Run pycmor's AWI-ESM3 LR ``core_atm`` rules through toypycmor, on synthetic data.

    uv run python examples/pycmor-core-atm/pycmor_core_atm.py core_atm.yaml work/

``core_atm.yaml`` is pycmor's ``awi-esm3-lr-variables/core_atm/cmip7_awiesm3-lr_core_atm.yaml``
(branch ``feat/cmip7-awiesm3-veg-hr``). The script

1. converts each rule to a toypycmor rule (``work/rules/<name>.toml``),
2. writes synthetic XIOS input files for every variable the rules read (random numbers),
3. runs ``toypycmor cmorize`` on each rule,
4. compares each output with pycmor's arithmetic (``coefficient * input``, summed over terms).

The conversion is a heuristic, not a translation of pycmor's pipelines: a coefficient of
``k / 3600`` is read as an accumulated field (``deaccumulate``, with a factor ``k``), ``k = ±1000``
as water density (``scale_by``), and ``1 / 9.80665`` as gravity (``scale_by``). Rules without
input files (``lr_fx``) are skipped. See README.md for what it showed.
"""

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

GRID = (
    'label = "g271"\n'
    'description = "OpenIFS TCO95 interpolated by XIOS to 400 longitude x 192 latitude points"\n'
)
GRAVITY = 'divide_by = "9.80665 m s-2"  # standard gravity: geopotential to height'
DENSITY = 'multiply_by = "1000 kg m-3"  # water density: m of water to kg m-2'
STEP = "[[steps]]\n"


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


def _plain_step(name: str, **fields: str) -> str:
    return STEP + f'step = "{name}"\n' + "".join(f'{k} = "{v}"\n' for k, v in fields.items())


def convert(rule: dict) -> str:
    """One toypycmor rule file for one pycmor rule."""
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

    head = [
        f"# converted from pycmor rule {rule['name']} ({rule['pipelines'][0]});"
        f" lr_scale={rule.get('lr_scale')}, lr_units={rule['lr_units']}\n",
        f'[rule]\nname = "{rule["name"]}"\ncompound_name = "{rule["compound_name"]}"\n\n',
    ]
    for t in terms:
        head.append(
            f"[inputs.{t['variable']}]\nunits = \"{t['units']}\"\npattern = '{t['pattern']}'\n\n"
        )
    head.append(f"[grid]\n{GRID}\n")

    steps = []
    if (len(terms) == 1 and factors[0] == 1) or (plain and not accumulated):
        steps += [
            _plain_step("awiesm3.steps:xios_time"),
            _plain_step("rename_to_output", input=terms[0]["variable"]),
        ]
    else:
        listed = ", ".join(
            f'{{ input = "{t["variable"]}", factor = {f:g} }}'
            for t, f in zip(terms, factors, strict=True)
        )
        steps += [
            STEP + f'step = "linear_combination"\nterms = [{listed}]\n',
            _plain_step("awiesm3.steps:xios_time"),
        ]
    if accumulated:
        steps.append(_plain_step("deaccumulate"))
    if gravity:
        steps.append(STEP + f'step = "scale_by"\n{GRAVITY}\n')
    if density:
        steps.append(STEP + f'step = "scale_by"\n{DENSITY}\n')
    if (
        not plain
        or accumulated
        or rule["expected_units"] != rule["lr_units"]
        or rule["lr_scale"] != 1
    ):
        steps.append(_plain_step("convert_units"))
    if "-p19-" in rule["compound_name"]:
        steps.append(_plain_step("select_pressure_levels"))
    steps.append(STEP + 'use = "finish"\n')
    return "".join(head + steps)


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
    (work / "rules").mkdir(parents=True, exist_ok=True)
    shutil.copy(AWIESM3 / "steps.toml", work)
    shutil.copytree(AWIESM3 / "awiesm3", work / "awiesm3", dirs_exist_ok=True)
    run = (AWIESM3 / "run.toml").read_text().replace("demo/outdata", "outdata")
    (work / "run.toml").write_text(run.replace("demo/cmorized", "cmorized"))

    skipped = [r["name"] for r in rules if r["pipelines"] == ["lr_fx"]]
    todo = [r for r in rules if r["name"] not in skipped]
    for rule in todo:
        (work / "rules" / f"{rule['name']}.toml").write_text(convert(rule))
    print(f"{len(todo)} rules converted, skipped (no input files): {', '.join(skipped) or 'none'}")
    print(f"{write_inputs(rules, work / 'outdata')} synthetic input file sets written")

    failed = 0
    for rule in todo:
        name = rule["name"]
        done = subprocess.run(
            [sys.executable, "-m", "toypycmor", "cmorize", "run.toml", f"rules/{name}.toml"],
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
