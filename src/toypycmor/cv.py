"""CMIP7 controlled vocabularies, file names and directories, through esgvoc.

The only module that imports esgvoc. The database is pinned (``DB_VERSION``); install it once
with ``esgvoc use cmip7@2.5.11 universe@3.4.12``. ``ESGVOC_HOME`` moves where esgvoc keeps it.
The universe database (``UNIVERSE_VERSION``, the one the cmip7 database was built against) holds
the registered grids; toypycmor doesn't read it, the official CMIP7 checker does.

esgvoc's term ids are lowercase (``awi``, ``picontrol``); files use the ``drs_name``
(``AWI``, ``piControl``). Lookups here go by ``drs_name``, as written in files.
"""

import re
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from functools import cache
from pathlib import PurePosixPath
from typing import Any

import numpy as np
import pandas as pd

from toypycmor.contract import Contract
from toypycmor.data import cmor_table

PROJECT = "cmip7"
DB_VERSION = "2.5.11"
UNIVERSE_VERSION = "3.4.12"
INSTALL = f"esgvoc use {PROJECT}@{DB_VERSION} universe@{UNIVERSE_VERSION}"
TRACKING_PREFIX = "hdl:21.14107/"

_VARIANT = re.compile(r"^(r\d+)(i\d+)(p\d+)(f\d+)$")


class CVError(RuntimeError):
    """The vocabulary database is missing, or the wrong version."""


@cache
def _api() -> Any:
    import esgvoc.api as ev

    install = f"run: {INSTALL}"
    try:
        project = ev.get_project(PROJECT)
    except Exception as err:  # esgvoc raises several types when nothing is installed
        raise CVError(f"no {PROJECT} vocabulary installed ({err}); {install}") from err
    if project is None:
        raise CVError(f"no {PROJECT} vocabulary installed; {install}")
    version = project.version
    if version != DB_VERSION:
        raise CVError(
            f"{PROJECT} vocabulary {version} is active, toypycmor is pinned to {DB_VERSION}; "
            + install
        )
    return ev


# How a registered grid_type is laid out in the file, as the official checker reads it
# (cc-plugin-wcrp mappings/grid_topology.toml): rectilinear -> regular. Curvilinear grids
# (tripolar, rotated pole) are not supported.
GRID_LAYOUT = {
    **dict.fromkeys(
        (
            "regular_latitude_longitude",
            "regular_gaussian",
            "linear_spectral_gaussian",
            "quadratic_spectral_gaussian",
            "spectral_gaussian",
        ),
        "regular",
    ),
    **dict.fromkeys(
        (
            "cubed_sphere",
            "cubic_octahedral_spectral_reduced_gaussian",
            "hierarchical_discrete_global_grid",
            "icosahedral_geodesic",
            "icosahedral_geodesic_dual",
            "reduced_gaussian",
            "spectral_reduced_gaussian",
            "unstructured_polygonal",
            "unstructured_quadrilateral",
            "unstructured_triangular",
            "yin_yang",
        ),
        "unstructured",
    ),
}


@cache
def _terms(collection: str) -> dict[str, Any]:
    """Terms of a collection keyed by drs_name (or id when it has none)."""
    terms = _api().get_all_terms_in_collection(PROJECT, collection)
    return {(getattr(t, "drs_name", None) or t.id): t for t in terms}


def _single(collection: str) -> str:
    (name,) = _terms(collection)
    return name


def _check_term(collection: str, value: str | None, field: str) -> list[str]:
    if value is None:
        return [f"{field}: missing"]
    terms = _terms(collection)
    if value in terms:
        return []
    by_id = {t.id: name for name, t in terms.items()}
    hint = f"; did you mean {by_id[value.lower()]!r}?" if value.lower() in by_id else ""
    return [f"{field}: {value!r} is not a CMIP7 {collection} term{hint}"]


def parent_of(experiment_id: str) -> tuple[str, str, str] | None:
    """Activity, experiment and MIP era of the experiment's parent, as files spell them
    (``("CMIP", "piControl-spinup", "CMIP7")``); ``None`` when it has none or is unknown."""
    term = _terms("experiment").get(experiment_id)
    if term is None or term.parent_experiment is None:
        return None

    def name(value: Any, collection: str) -> str:
        if not isinstance(value, str):
            return getattr(value, "drs_name", None) or value.id
        return {t.id: n for n, t in _terms(collection).items()}.get(value, value)

    return (
        name(term.parent_activity, "activity"),
        name(term.parent_experiment, "experiment"),
        name(term.parent_mip_era, "mip_era"),
    )


def _check_parent(ident: Any) -> list[str]:
    """The ``identity.parent`` section against the experiment's parent in the vocabulary."""
    parent, experiment = ident.parent, ident.experiment_id
    if experiment not in _terms("experiment"):
        return []  # experiment_id is reported already
    expected = parent_of(experiment)
    if expected is None:
        if parent is None:
            return []
        return [f"identity.parent: {experiment} has no parent experiment; leave the section out"]
    activity, parent_experiment, mip_era = expected
    if parent is None:
        return [
            f"identity.parent: missing; {experiment} branches from {parent_experiment}, so "
            "CMIP7 wants the parent run's variant_label, time_units, branch_time_in_parent "
            "and branch_time_in_child"
        ]
    problems = []
    for field, given, want in (
        ("activity_id", parent.activity_id, activity),
        ("experiment_id", parent.experiment_id, parent_experiment),
        ("mip_era", parent.mip_era, mip_era),
    ):
        if given is not None and given != want:
            problems.append(
                f"identity.parent.{field}: {given!r}, but {experiment}'s parent is {want!r}"
            )
    if parent.source_id is not None:
        problems += _check_term("source", parent.source_id, "identity.parent.source_id")
    if not _VARIANT.match(parent.variant_label):
        problems.append(
            f"identity.parent.variant_label: {parent.variant_label!r} is not r<n>i<n>p<n>f<n>"
        )
    (unit,) = _terms("time_unit").values()
    if not re.fullmatch(unit.regex, parent.time_units):
        problems.append(
            f"identity.parent.time_units: {parent.time_units!r} is not 'days since <date>'"
        )
    return problems


def check_contract(contract: Contract) -> list[str]:
    """Everything about the contract the vocabularies can check, before any data is read.

    Each problem names its field. Empty means fine.
    """
    _api()  # the pinned database, every time: term lookups below are cached
    ident, spec = contract.identity, contract.variable
    cn = spec.compound_name
    problems = []
    problems += _check_term("activity", ident.activity_id, "activity_id")
    problems += _check_term("institution", ident.institution_id, "institution_id")
    problems += _check_term("source", ident.source_id, "source_id")
    problems += _check_term("experiment", ident.experiment_id, "experiment_id")
    problems += _check_term("mip_era", ident.mip_era, "mip_era")
    problems += _check_term("nominal_resolution", ident.nominal_resolution, "nominal_resolution")
    problems += _check_term("license", ident.license_id, "license_id")
    if not _VARIANT.match(ident.variant_label):
        problems.append(f"variant_label: {ident.variant_label!r} is not r<n>i<n>p<n>f<n>")
    problems += _check_parent(ident)
    experiment = _terms("experiment").get(ident.experiment_id)
    activity = _terms("activity").get(ident.activity_id)
    if experiment is not None and activity is not None and experiment.activity != activity.id:
        owner = {t.id: name for name, t in _terms("activity").items()}.get(experiment.activity)
        problems.append(
            f"experiment_id: {ident.experiment_id!r} belongs to activity "
            f"{owner or experiment.activity!r}, not {ident.activity_id!r}"
        )
    grid = _terms("grid_label").get(contract.grid.label)
    problems += _check_term("grid_label", contract.grid.label, "grid.label")
    if grid is not None:
        registered = grid.grid_type.id if grid.grid_type else None
        layout = GRID_LAYOUT.get(registered or "")
        if layout != contract.grid.type:
            problems.append(
                f"grid.type: {contract.grid.type!r}, but {contract.grid.label!r} is registered as "
                f"{registered!r}"
                + (f", written as {layout!r}" if layout else ", which toypycmor can't write")
            )
        region = grid.region.drs_name if grid.region else None
        if region != cn.region:
            problems.append(
                f"grid.label: {contract.grid.label!r} covers region {region!r}, "
                f"the compound name says {cn.region!r}"
            )
    branded = _terms("branded_variable").get(cn.branded_name)
    if branded is None:
        problems.append(f"compound_name: no CMIP7 branded variable {cn.branded_name!r}")
    elif str(cn) not in branded.compound_name:
        known = ", ".join(sorted(branded.compound_name))
        problems.append(f"compound_name: {cn} is not requested; {cn.branded_name} has: {known}")
    return problems


FILE_NAME_FREQUENCIES: dict[str, str] = {
    "mon": "{:04d}{:02d}",
    "day": "{:04d}{:02d}{:02d}",
    "yr": "{:04d}",
}
"""The frequencies toypycmor can name a file for, with the format of each end of the time
range. Step-list validation refuses any other, so diagnose says so before a run."""


def time_range(times: np.ndarray, frequency: str) -> str:
    """``200001-200112`` for monthly data, ``20000101-20000131`` for daily, ``2000-2001`` yearly."""
    formats = FILE_NAME_FREQUENCIES
    if frequency not in formats:
        raise ValueError(f"no file-name time range for frequency {frequency!r}")
    if times.dtype.kind == "M":
        first, last = pd.Timestamp(times[0]), pd.Timestamp(times[-1])
    else:
        first, last = times[0], times[-1]
    fmt = formats[frequency]
    return "-".join(fmt.format(t.year, t.month, t.day) for t in (first, last))


def _drs_mapping(contract: Contract, time_range: str | None, version: str) -> dict[str, str]:
    ident, cn = contract.identity, contract.variable.compound_name
    mapping = {
        "drs_specs": _single("drs_specs"),
        "mip_era": ident.mip_era,
        "activity": ident.activity_id,
        "institution": ident.institution_id,
        "source": ident.source_id,
        "experiment": ident.experiment_id,
        "variant_label": ident.variant_label,
        "region": cn.region,
        "frequency": cn.frequency,
        "variable": contract.variable.out_name,
        "branding_suffix": cn.branding,
        "grid_label": contract.grid.label,
        "directory_date": version,
    }
    if time_range is not None:
        mapping["time_range"] = time_range
    return mapping


class DrsError(ValueError):
    pass


def _generate(kind: str, mapping: Mapping[str, str]) -> str:
    from esgvoc.apps.drs.generator import DrsGenerator

    _api()
    report = getattr(DrsGenerator(PROJECT), f"generate_{kind}_from_mapping")(mapping)
    if report.errors:
        raise DrsError(f"{kind}: " + "; ".join(str(e) for e in report.errors))
    return report.generated_drs_expression


def file_name(contract: Contract, time_range: str) -> str:
    return _generate("file_name", _drs_mapping(contract, time_range, "v00000000"))


def directory(contract: Contract, version: str) -> PurePosixPath:
    """The CMIP7 directory, ``version`` like ``v20261214``."""
    return PurePosixPath(_generate("directory", _drs_mapping(contract, None, version)))


def new_tracking_id() -> str:
    return TRACKING_PREFIX + str(uuid.uuid4())


def cell_measures(contract: Contract) -> str:
    """The branded variable's ``cell_measures`` (``area: areacella``), or ``""``.

    The vendored CMOR tables leave it empty; esgvoc's branded variable terms have it.
    """
    branded = _terms("branded_variable").get(contract.variable.compound_name.branded_name)
    return " ".join(getattr(branded, "cell_measures", None) or ())


def global_attributes(
    contract: Contract,
    *,
    tracking_id: str,
    creation_date: datetime,
    history: str | None = None,
) -> dict[str, str | float]:
    """The global attributes of one output file. ``tracking_id`` differs for every file."""
    ident, spec = contract.identity, contract.variable
    cn = spec.compound_name
    temporal, vertical, horizontal, area = cn.branding.split("-")
    variant = _VARIANT.match(ident.variant_label)
    if variant is None:
        raise ValueError(f"variant_label {ident.variant_label!r} is not r<n>i<n>p<n>f<n>")
    r, i, p, f = variant.groups()
    attrs = {
        "Conventions": cmor_table(cn.realm)["Header"]["Conventions"],
        "activity_id": ident.activity_id,
        "area_label": area,
        "branded_variable": cn.branded_name,
        "branding_suffix": cn.branding,
        "creation_date": creation_date.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_specs_version": _single("data_specs_version"),
        "drs_specs": _single("drs_specs"),
        "experiment_id": ident.experiment_id,
        "forcing_index": f,
        "frequency": cn.frequency,
        "grid_label": contract.grid.label,
        "horizontal_label": horizontal,
        "initialization_index": i,
        "institution_id": ident.institution_id,
        "license_id": ident.license_id or "",
        "mip_era": ident.mip_era,
        "nominal_resolution": ident.nominal_resolution or "",
        "physics_index": p,
        "product": cmor_table(cn.realm)["Header"]["product"],
        "realization_index": r,
        "realm": cn.realm,
        "region": cn.region,
        "source_id": ident.source_id,
        "temporal_label": temporal,
        "tracking_id": tracking_id,
        "variable_id": spec.out_name,
        "variant_label": ident.variant_label,
        "vertical_label": vertical,
    }
    parent = ident.parent
    expected = parent_of(ident.experiment_id)
    if parent is not None and expected is not None:
        activity, experiment, mip_era = expected
        attrs |= {
            "branch_time_in_child": float(parent.branch_time_in_child),
            "branch_time_in_parent": float(parent.branch_time_in_parent),
            "parent_activity_id": activity,
            "parent_experiment_id": experiment,
            "parent_mip_era": mip_era,
            "parent_source_id": parent.source_id or ident.source_id,
            "parent_time_units": parent.time_units,
            "parent_variant_label": parent.variant_label,
        }
    if contract.grid.description:
        attrs["grid"] = contract.grid.description
    measures = cell_measures(contract)
    if measures:
        # CF: variables cell_measures names that aren't in the file (areacella is published
        # once per grid, not with every variable).
        attrs["external_variables"] = " ".join(measures.split()[1::2])
    if history:
        attrs["history"] = history
    return attrs


def validate_global_attributes(attrs: Mapping[str, Any]) -> list[str]:
    """esgvoc's verdict on a file's global attributes: one line per problem."""
    from esgvoc.apps.ncattvalid import GAValidator

    _api()
    report = GAValidator(PROJECT).validate(dict(attrs))
    problems = [f"{name}: missing" for name in report.missing]
    problems += [str(e) for e in report.errors]
    return problems
