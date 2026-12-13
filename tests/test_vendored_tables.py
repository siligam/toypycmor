"""The vendored CMIP7 CMOR tables are the pinned ones and hold what the acceptance cases need."""

import hashlib
from importlib.resources import files

import pytest

from toypycmor.data import cmor_table

CHECKSUMS = {
    "CMIP7_atmos.json": "b896c2db8a8f320b0e3bae22d8687973d9cbd7d77ecffdce77d40e98cd9a8a2d",
    "CMIP7_coordinate.json": "04c2eb9e421821f415ff2bb63a18eb0476e4a02c905669f0f008d62e28fbdb12",
    "LICENSE": "2fb09b30c2ac4171e697ffbbb7009f86c4237345fd0d63b1daded9d38c32c0eb",
}


@pytest.mark.parametrize("name", sorted(CHECKSUMS))
def test_vendored_file_is_unchanged(name):
    data = files("toypycmor.data").joinpath("cmip7_cmor_tables", name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == CHECKSUMS[name]


@pytest.mark.parametrize(
    "branded",
    ["tas_tavg-h2m-hxy-u", "rsut_tavg-u-hxy-u", "ta_tavg-p19-hxy-air"],
)
def test_acceptance_variables_are_in_the_atmos_table(branded):
    assert branded in cmor_table("atmos")["variable_entry"]


def test_tas_entry():
    tas = cmor_table("atmos")["variable_entry"]["tas_tavg-h2m-hxy-u"]
    assert tas["out_name"] == "tas"
    assert tas["units"] == "K"
    assert tas["cell_methods"] == "area: time: mean"
    assert tas["dimensions"] == ["longitude", "latitude", "time", "height2m"]


def test_coordinates_the_cases_need():
    axes = cmor_table("coordinate")["axis_entry"]
    assert float(axes["height2m"]["value"]) == 2.0
    assert len(axes["plev19"]["requested"]) == 19


def test_unknown_table_names_the_available_ones():
    with pytest.raises(FileNotFoundError, match="available: \\['atmos', 'coordinate'\\]"):
        cmor_table("ocean")
