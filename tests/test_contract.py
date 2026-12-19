import pytest

from toypycmor.contract import (
    CompoundName,
    CompoundNameError,
    Grid,
    Input,
    InputSpec,
    TableError,
    VariableSpec,
)


class TestCompoundName:
    def test_parse(self):
        name = CompoundName.parse("atmos.tas.tavg-h2m-hxy-u.mon.glb")
        assert (name.realm, name.root, name.branding) == ("atmos", "tas", "tavg-h2m-hxy-u")
        assert (name.frequency, name.region) == ("mon", "glb")
        assert name.branded_name == "tas_tavg-h2m-hxy-u"
        assert name.temporal_label == "tavg"
        assert str(name) == "atmos.tas.tavg-h2m-hxy-u.mon.glb"

    @pytest.mark.parametrize(
        "text", ["seaIce.siconc.tavg-u-hxy-u.mon.nh", "atmos.tas.tavg-h2m-hxy-u.mon.30S-90S"]
    )
    def test_case_is_kept(self, text):
        # Real AWI rules: camel-case realms and upper-case regions.
        assert str(CompoundName.parse(text)) == text

    @pytest.mark.parametrize(
        "text, match",
        [
            ("Amon.tas", "realm.root.branding.frequency.region"),
            ("atmos.tas_tavg-h2m-hxy-u.mon.glb", "realm.root.branding"),
            ("atmos.tas.tavg-h2m.mon.glb", "four labels"),
            ("atmos..tavg-h2m-hxy-u.mon.glb", "realm.root"),
        ],
    )
    def test_malformed(self, text, match):
        with pytest.raises(CompoundNameError, match=match):
            CompoundName.parse(text)


class TestVariableSpec:
    def test_tas(self):
        spec = VariableSpec.from_tables("atmos.tas.tavg-h2m-hxy-u.mon.glb")
        assert (spec.out_name, spec.units, spec.cell_methods) == ("tas", "K", "area: time: mean")
        assert spec.missing_value == 1e20
        assert [a.out_name for a in spec.dimension_axes] == ["time", "lat", "lon"]
        (height,) = spec.scalar_axes
        assert (height.out_name, height.value, height.units) == ("height", 2.0, "m")
        assert spec.time_axis is not None and spec.time_axis.must_have_bounds
        assert spec.approx_interval_days == pytest.approx(30.4375)

    def test_ta_levels(self):
        spec = VariableSpec.from_tables("atmos.ta.tavg-p19-hxy-air.mon.glb")
        plev = next(a for a in spec.axes if a.key == "plev19")
        assert plev.out_name == "plev" and len(plev.requested) == 19
        assert plev.requested[0] == 100000.0 and plev.stored_direction == "decreasing"
        assert not plev.must_have_bounds
        assert [a.out_name for a in spec.dimension_axes] == ["time", "plev", "lat", "lon"]

    def test_rsut_is_positive_up(self):
        spec = VariableSpec.from_tables("atmos.rsut.tavg-u-hxy-u.mon.glb")
        assert (spec.units, spec.positive, spec.scalar_axes) == ("W m-2", "up", ())

    def test_unknown_branding_lists_the_known_ones(self):
        with pytest.raises(TableError, match="tas_tavg-h2m-hxy-u"):
            VariableSpec.from_tables("atmos.tas.tavg-h10m-hxy-u.mon.glb")

    def test_unknown_realm(self):
        with pytest.raises(TableError, match="available"):
            VariableSpec.from_tables("ocean.tos.tavg-u-hxy-sea.mon.glb")


class TestParts:
    def test_input_variable_defaults_to_name(self):
        assert Input("2t").variable == "2t"
        assert Input("t2m", variable="2t").variable == "2t"

    def test_input_spec_keeps_order_and_refuses_duplicates(self):
        spec = InputSpec([Input("tisr"), Input("tsr")])
        assert list(spec) == ["tisr", "tsr"]
        with pytest.raises(ValueError, match="twice"):
            InputSpec([Input("a"), Input("a")])
        with pytest.raises(ValueError, match="at least one"):
            InputSpec([])

    def test_grid_types(self):
        assert Grid(label="g235", type="unstructured").type == "unstructured"
        with pytest.raises(ValueError, match="known: regular, unstructured"):
            Grid(label="g229", type="curvilinear")

    def test_contract_is_hashable(self, tas_contract):
        assert hash(tas_contract) == hash(tas_contract)
