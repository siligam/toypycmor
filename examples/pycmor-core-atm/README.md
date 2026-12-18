# pycmor's AWI-ESM3 LR core_atm rules, run through toypycmor

A quick check of what carries over from pycmor. `pycmor_core_atm.py` takes the 30 rules of
pycmor's `awi-esm3-lr-variables/core_atm/cmip7_awiesm3-lr_core_atm.yaml` (branch
`feat/cmip7-awiesm3-veg-hr`, December 2026), converts them to toypycmor rules, runs each on
synthetic input and compares the numbers with pycmor's arithmetic.

```sh
git -C path/to/pycmor show origin/feat/cmip7-awiesm3-veg-hr:awi-esm3-lr-variables/core_atm/cmip7_awiesm3-lr_core_atm.yaml > core_atm.yaml
uv run python examples/pycmor-core-atm/pycmor_core_atm.py core_atm.yaml work/
```

`work/` then holds the converted rule set (`work/rules.yaml`) and run file (`work/run.yaml`), the synthetic input (`work/outdata/`)
and the CMORized files (`work/cmorized/`).

## What it showed

- 29 of 30 rules convert and run. The 30th, `areacella_atmos`, is a fixed field built from the
  mesh, with no input files; toypycmor has no mesh input, so it is skipped.
- For all 29, the output equals pycmor's `sum(coefficient * input)` to a relative tolerance of
  1e-5. For the five pressure-level variables (`ta`, `ua`, `va`, `hus`, `zg`) that holds on the
  19 levels the table asks for (the synthetic input has 20).
- pycmor's `lr_scale` and `coefficient` hide what the factor is. In toypycmor the rule names it:
  - `k / 3600` on an accumulated field is `linear_combination` (the sign) plus `deaccumulate`
    (the 1/3600, from the run file's accumulation period, which can be checked against the
    model's own configuration);
  - `1000 / 3600` for precipitation is `deaccumulate` plus `scale_by` with `1000 kg m-3`;
  - `0.10197` for `zg` is `scale_by` with `9.80665 m s-2`.

  Units follow from the steps, so a missing or misplaced one is refused with the units named.
  Before `scale_by` existed, `prc`, `pr` and `zg` stopped at `convert_units` for that reason.

## What it does not show

- **Synthetic data.** The input is random numbers with the right names, units and shape.
  It shows that the rules validate and the arithmetic agrees, not how real files behave.
- **A heuristic conversion.** The script reads a coefficient of `k / 3600` as an accumulated
  field, and so on. A different reading of a rule could behave differently, and pycmor's
  pipelines (`lr_monthly`, `lr_linear`) are not translated step by step.
- **pycmor itself was not run.** The comparison is with pycmor's formula, not with files written
  by pycmor.
- **Only `core_atm`.** Land, ocean, sea ice and the other tiers (FESOM, GRIB) are not covered.
