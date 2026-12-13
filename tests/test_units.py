import pytest

from toypycmor.units import UnitsError, same_units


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
