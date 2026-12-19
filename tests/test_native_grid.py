"""Native (unstructured) grid: daily maximum 2 m temperature from XIOS output on OpenIFS's own
grid, as AWI-ESM3 writes ``atmos_day_minmax_tasmax_*`` (one ``cell`` dimension, ``bounds_lat``
and ``bounds_lon`` with 4 vertices), to the CMOR layout on ``i``."""

import numpy as np
import pytest
import xarray as xr
from conftest import IDENTITY, MODEL, RULES, xios

from toypycmor.cmorize import cmorize
from toypycmor.contract import CELL_AXIS, Grid, build_contract
from toypycmor.rules import RunConfig
from toypycmor.steps.builtin import BUILTIN

CELLS = (8, 16)  # 128 cells


TASMAX = "atmos.tas.tmax-h2m-hxy-u.day.glb"


@pytest.fixture
def native_rule():
    return RULES["tasmax"]  # the example rule set's


def native_contract():
    from toypycmor.contract import Input, InputSpec

    return build_contract(
        TASMAX,
        IDENTITY,
        InputSpec([Input("tasmax", units="K")]),
        Grid(label="g235", type="unstructured"),
        model=MODEL,
    )


def run(rule, xios_files, tmp_path, cells=CELLS):
    xios_files(
        "atmos_day_minmax_tasmax",
        {"tasmax": "K"},
        years=range(2000, 2001),
        daily=True,
        cells=cells,
        operation="maximum",
        ranges={"tasmax": (220.0, 320.0)},
    )
    config = RunConfig(
        IDENTITY, model=MODEL, input_dir=xios_files.directory, output_root=tmp_path / "cmor"
    )
    return cmorize(rule, config, version="v20261220")[0].path


class TestContract:
    def test_cell_index_replaces_latitude_and_longitude(self):
        contract = native_contract()
        assert [a.out_name for a in contract.dimension_axes] == ["time", "i"]
        assert [a.out_name for a in contract.horizontal_axes] == ["latitude", "longitude"]
        assert contract.horizontal_bounds_name(contract.horizontal_axes[0]) == "vertices_latitude"

    def test_regular_grid_keeps_the_table_dimensions(self, tas_contract):
        assert [a.out_name for a in tas_contract.dimension_axes] == ["time", "lat", "lon"]
        assert tas_contract.horizontal_bounds_name(tas_contract.horizontal_axes[0]) == "lat_bnds"


class TestCellVertices:
    def native(self):
        ds = xios({"tasmax": "K"}, 3, daily=True, cells=CELLS, operation="maximum")
        return ds.rename(cell="i", lat="latitude", lon="longitude")

    def test_vertices_come_from_the_input_as_float64(self):
        out = BUILTIN["set_spatial_bounds"](self.native(), native_contract())
        assert out["vertices_latitude"].dims == ("i", "vertices")
        assert out["vertices_longitude"].dtype == np.float64
        assert out["latitude"].dtype == np.float64
        assert out["latitude"].attrs["bounds"] == "vertices_latitude"
        assert "bounds_lat" not in out.variables
        # float32 0.0 and 360.0 edges stay exact
        assert out["vertices_longitude"].values.min() == 0.0
        assert out["vertices_longitude"].values.max() == 360.0

    def test_vertices_cant_be_inferred(self):
        from toypycmor.steps import StepError

        ds = self.native().drop_vars(["bounds_lat", "bounds_lon"])
        with pytest.raises(StepError, match="latitude: no cell vertices"):
            BUILTIN["set_spatial_bounds"](ds, native_contract())


class TestCmorize:
    def test_file_has_the_cmor_layout(self, native_rule, xios_files, tmp_path):
        path = run(native_rule, xios_files, tmp_path)
        assert "_day_glb_g235_" in path.name
        ds = xr.open_dataset(path, decode_times=False)
        assert ds["tas"].dims == ("time", CELL_AXIS.out_name)
        assert ds["tas"].encoding["coordinates"].split() == ["height", "latitude", "longitude"]
        assert ds["vertices_latitude"].dims == ("i", "vertices")
        assert ds["i"].dtype.kind == "i"
        assert ds["latitude"].attrs["standard_name"] == "latitude"
        assert "axis" not in ds["latitude"].attrs
        assert ds["tas"].attrs["cell_methods"] == "area: mean time: maximum"
        assert not {"lat", "lon", "cell", "bounds_lat", "nvertex"} & set(ds.variables)

    def test_values_are_the_input_values(self, native_rule, xios_files, tmp_path):
        path = run(native_rule, xios_files, tmp_path)
        out = xr.open_dataset(path)
        (raw,) = sorted(xios_files.directory.glob("*.nc"))
        inp = xr.open_dataset(raw)
        np.testing.assert_array_equal(out["tas"].values, inp["tasmax"].values)
        np.testing.assert_array_equal(out["latitude"].values, inp["lat"].values.astype("f8"))

    def test_regular_rule_refuses_native_input(self, xios_files, tmp_path):
        ds = xios({"tasmax": "K"}, 3, daily=True, cells=CELLS, operation="maximum")
        contract = native_contract()
        regular = build_contract(TASMAX, IDENTITY, contract.inputs, Grid(label="g271"), model=MODEL)
        from awiesm3.steps import xios_time

        from toypycmor.steps import StepError

        with pytest.raises(StepError, match="native grid"):
            xios_time(ds, regular)
        with pytest.raises(StepError, match="no 'cell' dimension"):
            xios_time(xios({"tasmax": "K"}, 3, daily=True), contract)


def test_grid_type_must_match_the_registered_one():
    from toypycmor import cv

    contract = native_contract()
    assert not [p for p in cv.check_contract(contract) if p.startswith("grid")]
    wrong = build_contract(
        TASMAX, IDENTITY, contract.inputs, Grid(label="g271", type="unstructured"), model=MODEL
    )
    assert any("registered as 'regular_latitude_longitude'" in p for p in cv.check_contract(wrong))


def test_diagnose_passes_every_stage(native_rule, xios_files, tmp_path):
    from toypycmor.diagnose import diagnose

    xios_files(
        "atmos_day_minmax_tasmax",
        {"tasmax": "K"},
        years=range(2000, 2001),
        daily=True,
        cells=CELLS,
        operation="maximum",
    )
    config = RunConfig(IDENTITY, model=MODEL, input_dir=xios_files.directory)
    found = diagnose(native_rule, config)
    assert found.ok, str(found)


class TestChecks:
    def finished(self, native_rule, xios_files, tmp_path):
        return xr.open_dataset(run(native_rule, xios_files, tmp_path))

    def test_coordinates_must_name_latitude_and_longitude(self, native_rule, xios_files, tmp_path):
        from toypycmor.checks.output import coordinate_attrs_correct

        ds = self.finished(native_rule, xios_files, tmp_path)
        contract = native_contract()
        assert coordinate_attrs_correct(ds, contract).status.name == "PASS"
        tas = ds["tas"].copy()
        tas.encoding["coordinates"] = "height"
        result = coordinate_attrs_correct(ds.assign(tas=tas), contract)
        assert "doesn't name ['latitude', 'longitude']" in result.message

    def test_vertices_need_three_or_more(self, native_rule, xios_files, tmp_path):
        from toypycmor.checks.output import bounds_shape_valid

        ds = self.finished(native_rule, xios_files, tmp_path)
        assert bounds_shape_valid(ds, native_contract()).status.name == "PASS"
        two = ds.isel(vertices=slice(0, 2))
        assert "expected (128, k >= 3)" in bounds_shape_valid(two, native_contract()).message
