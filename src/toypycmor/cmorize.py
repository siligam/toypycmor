"""One rule from input files to checked CMIP7 files."""

from toypycmor import cv
from toypycmor.checks import Finding
from toypycmor.esmtools import warn_on_mismatch
from toypycmor.pipeline import validate_rule
from toypycmor.rules import Rule, RuleError, RunConfig, periods
from toypycmor.run import run
from toypycmor.sources import open_inputs
from toypycmor.write import WriteError, Written, write


def file_periods(config: RunConfig, years: tuple[int, int] | None = None) -> list[tuple[int, int]]:
    """The periods that get one file each: the run's years (or ``years`` inside them) split by
    ``output.years_per_file``. Without ``years_per_file`` and ``years``, the run's years may be
    unknown, and the result is ``[]`` (all input, one file)."""
    per_file = config.years_per_file
    if config.years is None:
        if years is not None or per_file is not None:
            what = "--years" if years is not None else "output.years_per_file"
            problem = f"{what} needs the run's years: set input.years or model.finished_config"
            raise RuleError(f"run file {config.source}", [problem])
        return []
    if years is None:
        years = config.years
    elif not (config.years[0] <= years[0] <= years[1] <= config.years[1]):
        first, last = config.years
        problem = f"years {years[0]}-{years[1]} are not inside the run's years {first}-{last}"
        raise RuleError("years", [problem])
    return periods(years, per_file)


def cmorize(
    rule: Rule,
    config: RunConfig,
    *,
    version: str | None = None,
    overwrite: bool = False,
    years: tuple[int, int] | None = None,
) -> tuple[Written, ...]:
    """Validate, check the vocabularies, then per period: open the inputs, run the steps, write.

    Everything that can be checked without data is checked before any input is opened. With
    ``output.years_per_file`` there is one file per period, written one after another; ``years``
    restricts the call to those years of the run. If a period fails, the later ones are not run.
    """
    if config.input_dir is None or config.output_root is None:
        raise ValueError("the run file needs input.directory and output.root")
    chosen = file_periods(config, years)
    warn_on_mismatch(config.model, config.years)
    contract = rule.contract(config.identity, config.model)
    pipeline = validate_rule(rule, contract)
    problems = cv.check_contract(contract)
    if problems:
        raise WriteError(
            f"rule {rule.name!r} fails the CMIP7 vocabularies",
            [Finding("vocabulary", contract.output_name, p) for p in problems],
        )
    written = []
    for period in chosen or [None]:
        try:
            ds = open_inputs(
                contract,
                config.input_dir,
                years=period,
                units_table=config.units_table,
                time_stamps=config.time_stamps,
            )
            result = run(pipeline, ds)
            written.append(
                write(
                    result.dataset,
                    contract,
                    config.output_root,
                    steps=[r.label for r in result.record],
                    time_units=config.time_units,
                    version=version,
                    overwrite=overwrite,
                )
            )
        except Exception as err:
            if period is None or config.years_per_file is None:
                raise
            first, last = period
            err.add_note(
                f"failed in the period {first}-{last} of rule {rule.name!r}; later periods not run"
            )
            if written:
                err.add_note("written before: " + ", ".join(str(w.path) for w in written))
            raise
    return tuple(written)
