import pytest

from toypycmor.units import UnitsError, conversion, same_units


@pytest.mark.parametrize(
    "a, b",
    [("K", "K"), ("K", "kelvin"), ("W m-2", "W/m^2"), ("J m-2", "W s m-2"), ("1", "1")],
)
def test_same(a, b):
    assert same_units(a, b)


@pytest.mark.parametrize(
    "a, b",
    [("degC", "K"), ("hPa", "Pa"), ("1", "%"), ("J m-2", "W m-2"), ("K", "m")],
)
def test_different(a, b):
    assert not same_units(a, b)


def test_unparseable():
    with pytest.raises(UnitsError, match="furlongs per wombat"):
        same_units("furlongs per wombat", "K")


def test_durations_and_rates():
    from toypycmor.units import duration_seconds, per_second

    assert duration_seconds("1 hour") == 3600
    assert duration_seconds("3 h") == 10800
    assert duration_seconds("1 day") == 86400
    for bad in ("1 m", "-1 h", "soon"):
        with pytest.raises(UnitsError):
            duration_seconds(bad)
    assert per_second("J m-2") == "J m-2 s-1"
    assert per_second("kg m-2") == "kg m-2 s-1"
    assert conversion(per_second("J m-2"), "W m-2") == (1.0, 0.0)
