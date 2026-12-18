"""Helpers for ``tutorial.ipynb``: the code that draws the check table, kept out of the notebook."""

import xarray as xr
from IPython.display import HTML

from toypycmor.checks import CHECKS, run_checks
from toypycmor.contract import Contract
from toypycmor.pipeline import Pipeline

_COLOURS = {"pass": "#cdebd5", "fail": "#f6d0d0", "na": "#eeeeee"}
_MARKS = {"pass": "✓", "fail": "✗", "na": "–"}


def check_table(pipeline: Pipeline, ds: xr.Dataset, contract: Contract) -> tuple[HTML, xr.Dataset]:
    """Apply the steps one at a time, run every output check after each, and draw the result.

    Returns the HTML table (one column per step, one row per output check, a ★ where a check
    first becomes true, and the units of the output underneath) and the dataset after the last
    step. This is what ``run()`` does, with every intermediate state kept.
    """
    output_checks = sorted(n for n, c in CHECKS.items() if c.scope == "output")
    columns = ["input"]
    states = [run_checks(ds, contract, scope="output")]
    units = ["–"]
    data = ds
    name = contract.output_name
    for s in pipeline.steps:
        data = s(data, contract)
        columns.append(s.label.replace(" (finish)", "*"))
        states.append(run_checks(data, contract, scope="output"))
        units.append(data[name].attrs.get("units", "–") if name in data else "–")

    def cell(i: int, check: str) -> str:
        status = states[i][check].status
        newly_true = status == "pass" and (i == 0 or states[i - 1][check].status != "pass")
        star = " ★" if newly_true else ""
        return (
            f'<td style="background:{_COLOURS[status]};text-align:center">'
            f"{_MARKS[status]}{star}</td>"
        )

    head = "".join(
        f'<th style="writing-mode:vertical-rl;transform:rotate(180deg);font-weight:normal">{c}</th>'
        for c in columns
    )
    body = "".join(
        f"<tr><td>{check}</td>{''.join(cell(i, check) for i in range(len(columns)))}</tr>"
        for check in output_checks
    )
    unit_row = (
        "<tr><td><i>units of the output</i></td>"
        + "".join(f'<td style="font-size:10px;text-align:center">{u}</td>' for u in units)
        + "</tr>"
    )
    table = (
        f"<table><tr><th></th>{head}</tr>{body}{unit_row}</table>"
        "<p>* = step from the fragment <code>finish</code></p>"
    )
    return HTML(table), data
