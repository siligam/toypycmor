"""One rule from input files to a checked CMIP7 file."""

from toypycmor import cv
from toypycmor.checks import Finding
from toypycmor.esmtools import warn_on_mismatch
from toypycmor.pipeline import validate_rule
from toypycmor.rules import Rule, RunConfig
from toypycmor.run import run
from toypycmor.sources import open_inputs
from toypycmor.write import WriteError, Written, write


def cmorize(
    rule: Rule, config: RunConfig, *, version: str | None = None, overwrite: bool = False
) -> Written:
    """Validate, check the vocabularies, open the inputs, run the steps, write.

    Everything that can be checked without data is checked before the inputs are opened.
    """
    if config.input_dir is None or config.output_root is None:
        raise ValueError("the run file needs input.directory and output.root")
    warn_on_mismatch(config.model, config.years)
    contract = rule.contract(config.identity, config.model)
    pipeline = validate_rule(rule, contract)
    problems = cv.check_contract(contract)
    if problems:
        raise WriteError(
            f"rule {rule.name!r} fails the CMIP7 vocabularies",
            [Finding("vocabulary", contract.output_name, p) for p in problems],
        )
    ds = open_inputs(
        contract,
        config.input_dir,
        years=config.years,
        units_table=config.units_table,
        time_stamps=config.time_stamps,
    )
    result = run(pipeline, ds)
    return write(
        result.dataset,
        contract,
        config.output_root,
        steps=[r.label for r in result.record],
        time_units=config.time_units,
        version=version,
        overwrite=overwrite,
    )
