"""Writing: CMIP7 names, atomic, reopened and checked; refusals leave nothing behind."""

import dataclasses

import dask.array
import netCDF4
import numpy as np
import pytest
import xarray as xr
from conftest import IDENTITY
from test_steps import CASES, inputs, pipeline, snapshot

from toypycmor import cv
from toypycmor import write as write_module
from toypycmor.checks import run_checks
from toypycmor.contract import build_contract
from toypycmor.run import run
from toypycmor.write import MAX_CHUNKS, MIN_CHUNK_BYTES, WriteError, steps_per_chunk, write


def files(root):
    return sorted(p.relative_to(root) for p in root.rglob("*") if p.is_file())


def produce(name, make_xios):
    p = pipeline(name)
    return p, run(p, inputs(name, make_xios))


@pytest.mark.usefixtures("awiesm3_steps")
@pytest.mark.parametrize("name", CASES)
def test_the_cases_are_written_and_pass_on_reopen(name, make_xios, tmp_path):
    p, result = produce(name, make_xios)
    before, meta = snapshot(result.dataset)
    labels = [r.label for r in result.record]
    written = write(result.dataset, p.contract, tmp_path, steps=labels, version="v20261214")
    assert written.report.ok
    assert files(tmp_path) == [written.path.relative_to(tmp_path)]
    assert written.path.parent.name == "v20261214"
    with xr.open_dataset(written.path) as ds:
        assert ds.attrs["tracking_id"] == written.tracking_id
        assert ds.attrs["history"].endswith(", ".join(labels))
        assert run_checks(ds, p.contract, scope="output").ok
    xr.testing.assert_identical(result.dataset, before)
    assert {
        n: (dict(v.attrs), dict(v.encoding)) for n, v in result.dataset.variables.items()
    } == meta


@pytest.mark.usefixtures("awiesm3_steps")
def test_the_file_on_disk(make_xios, tmp_path):
    """What CF and CMIP7 want, read back without xarray's decoding."""
    p, result = produce("tas", make_xios)
    path = write(result.dataset, p.contract, tmp_path).path
    with netCDF4.Dataset(path) as nc:
        assert nc["tas"].dtype == np.float32 and nc["tas"]._FillValue == np.float32(1e20)
        # The branch times are doubles (CMIP7 attr_specs), the other parent attributes text.
        assert nc.branch_time_in_parent == 1826.0 and nc.branch_time_in_parent.dtype == np.float64
        assert nc.parent_experiment_id == "piControl-spinup"
        # cc-plugin-wcrp wants missing_value next to _FillValue, same value and type.
        assert nc["tas"].missing_value == np.float32(1e20)
        assert nc["tas"].missing_value.dtype == np.float32
        assert nc["tas"].coordinates == "height"
        for name in ("time", "lat", "lon", "height", "time_bnds", "lat_bnds", "lon_bnds"):
            assert "_FillValue" not in nc[name].ncattrs(), name
            assert "missing_value" not in nc[name].ncattrs(), name
        for name in ("time_bnds", "lat_bnds", "lon_bnds"):
            assert "coordinates" not in nc[name].ncattrs(), name
        assert nc["time"].dtype == np.float64 and nc["time_bnds"].dtype == np.float64
        assert nc["time"].units == "days since 1850-01-01"
        assert nc["time"][0] == (nc["time_bnds"][0, 0] + nc["time_bnds"][0, 1]) / 2
        assert "coordinates" not in nc.ncattrs()
        filters = nc["tas"].filters()
        assert (filters["zlib"], filters["complevel"], filters["shuffle"]) == (True, 1, True)
        assert not nc["lat"].filters()["zlib"]  # coordinates stay uncompressed, as with CMOR
        # A small file is one chunk: CMIP7 wants chunks of at least 4 MiB unless there's one.
        assert nc["tas"].chunking() == list(nc["tas"].shape)


@pytest.mark.usefixtures("awiesm3_steps")
def test_the_input_files_storage_is_not_carried_over(make_xios, tmp_path):
    """Regression: real AWI-ESM3 XIOS files are blosc_zstd-compressed with one chunk per time
    step (Levante, 1850 piControl). tas keeps the input variable, so its encoding reached the
    writer, and netCDF refused it: "Unsupported value for compression kwarg"."""
    p, result = produce("tas", make_xios)
    tas = result.dataset["tas"].copy(deep=False)
    tas.encoding = {
        **tas.encoding,
        "zlib": False,
        "blosc": {"compressor": "blosc_zstd", "shuffle": 1},
        "complevel": 3,
        "chunksizes": (1, 8, 16),
        "preferred_chunks": {"time_counter": 1, "lat": 8, "lon": 16},
        "contiguous": False,
        "source": "/work/somewhere/atm_remapped_1m_2t_1m_1850-1850.nc",
        "original_shape": (12, 8, 16),
    }
    ds = result.dataset.assign(tas=tas)
    written = write(ds, p.contract, tmp_path)
    assert written.report.ok
    with netCDF4.Dataset(written.path) as nc:
        filters = nc["tas"].filters()
        assert (filters["zlib"], filters["complevel"], filters["shuffle"]) == (True, 1, True)
        assert not filters.get("blosc")
    assert ds["tas"].encoding["complevel"] == 3  # the input dataset is left alone


@pytest.mark.usefixtures("awiesm3_steps")
def test_each_file_gets_its_own_tracking_id(make_xios, tmp_path):
    p, result = produce("tas", make_xios)
    first = write(result.dataset, p.contract, tmp_path / "a")
    second = write(result.dataset, p.contract, tmp_path / "b")
    assert first.tracking_id != second.tracking_id


@pytest.mark.usefixtures("awiesm3_steps")
def test_an_existing_file_is_not_replaced_silently(make_xios, tmp_path):
    p, result = produce("tas", make_xios)
    first = write(result.dataset, p.contract, tmp_path, version="v20261214")
    with pytest.raises(FileExistsError):
        write(result.dataset, p.contract, tmp_path, version="v20261214")
    again = write(result.dataset, p.contract, tmp_path, version="v20261214", overwrite=True)
    assert again.path == first.path and again.tracking_id != first.tracking_id


@pytest.mark.usefixtures("awiesm3_steps")
def test_vocabulary_mistakes_stop_before_writing(make_xios, tmp_path):
    p, result = produce("tas", make_xios)
    bad = dataclasses.replace(IDENTITY, source_id="AWI-ESM9")
    contract = build_contract(p.contract.variable, bad, p.contract.inputs, p.contract.grid)
    with pytest.raises(WriteError, match="source_id: 'AWI-ESM9' is not a CMIP7 source term"):
        write(result.dataset, contract, tmp_path)
    assert files(tmp_path) == []


def test_unfinished_data_stops_before_writing(tas_contract, make_xios, tmp_path):
    with pytest.raises(WriteError, match=r"\[before writing\] output_present"):
        write(make_xios({"2t": "K"}), tas_contract, tmp_path)
    assert files(tmp_path) == []


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_file_failing_on_reopen_is_removed(make_xios, tmp_path, monkeypatch):
    p, result = produce("tas", make_xios)
    monkeypatch.setattr(cv, "validate_global_attributes", lambda attrs: ["license_id: pretend"])
    with pytest.raises(WriteError, match=r"global_attributes_valid: license_id: pretend"):
        write(result.dataset, p.contract, tmp_path)
    assert files(tmp_path) == []


def test_the_calendar_is_kept(tas_contract, make_cmorized, tmp_path):
    cftime = pytest.importorskip("cftime")
    ds = make_cmorized(tas_contract)
    edges = [cftime.Datetime360Day(2000 + m // 12, m % 12 + 1, 1) for m in range(25)]
    bounds = np.array([edges[:-1], edges[1:]], dtype=object).T
    mid = np.array([s + (e - s) / 2 for s, e in bounds], dtype=object)
    ds = ds.assign_coords(time=("time", mid, ds["time"].attrs))
    ds["time_bnds"] = (("time", "bnds"), bounds)
    path = write(ds, tas_contract, tmp_path).path
    assert path.name.endswith("_200001-200112.nc")
    with netCDF4.Dataset(path) as nc:
        assert nc["time"].calendar == "360_day"


def test_standard_dates_before_1582_keep_their_calendar(tas_contract, make_cmorized, tmp_path):
    # The standard calendar is Julian before 1582-10-15, so proleptic_gregorian would be wrong
    # there; xarray holds such dates as cftime objects, and those keep "standard".
    cftime = pytest.importorskip("cftime")
    ds = make_cmorized(tas_contract)
    edges = [cftime.DatetimeGregorian(1500 + m // 12, m % 12 + 1, 1) for m in range(25)]
    bounds = np.array([edges[:-1], edges[1:]], dtype=object).T
    mid = np.array([s + (e - s) / 2 for s, e in bounds], dtype=object)
    ds = ds.assign_coords(time=("time", mid, ds["time"].attrs))
    ds["time_bnds"] = (("time", "bnds"), bounds)
    path = write(ds, tas_contract, tmp_path).path
    with netCDF4.Dataset(path) as nc:
        assert nc["time"].calendar == "standard"


def _with_values(ds, name, change):
    """``ds`` with ``change`` applied to a copy of the output variable's values."""
    values = ds[name].values.astype("float64")
    change(values)
    out = ds.copy()
    out[name] = ds[name].copy(data=values)
    return out


def test_the_values_are_summarized(tas_contract, make_cmorized, tmp_path):
    one_missing = lambda v: v.__setitem__((3, 0, 0), np.nan)  # noqa: E731
    ds = _with_values(make_cmorized(tas_contract), "tas", one_missing)
    written = write(ds, tas_contract, tmp_path)
    values = written.values
    assert values is not None
    data = ds["tas"].values
    assert values.minimum == pytest.approx(np.nanmin(data))
    assert values.maximum == pytest.approx(np.nanmax(data))
    assert values.mean == pytest.approx(np.nanmean(data))
    assert (values.missing, values.size, values.units) == (1, data.size, "K")
    assert str(values).startswith("values: ") and "; 1 of " in str(values)


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda v: v.__setitem__((0, 1, 1), np.inf), "1 infinite value(s)"),
        (lambda v: v.__setitem__((0, 1, 1), 1e39), "1 infinite value(s)"),
        (lambda v: v.__setitem__(5, np.nan), "1 time step(s) without a valid value: 2000-06-16"),
        (lambda v: v.__setitem__(..., np.nan), "no valid value at all"),
    ],
    ids=["infinite", "too large for float32", "empty month", "all missing"],
)
def test_bad_values_stop_the_write(tas_contract, make_cmorized, tmp_path, change, message):
    ds = _with_values(make_cmorized(tas_contract), "tas", change)
    with pytest.raises(WriteError, match="the written values fail checks") as info:
        write(ds, tas_contract, tmp_path)
    assert [str(f) for f in info.value.findings] == [f"values (tas): {message}"]
    assert files(tmp_path) == []


def test_the_input_is_read_once(tas_contract, make_cmorized, tmp_path):
    """The values are summarized from the written file, not by reading the input again."""
    dask_array = pytest.importorskip("dask.array")
    reads = []

    def read(block):
        if block.size > 1:  # dask probes with empty blocks
            reads.append(block.shape)
        return block

    ds = make_cmorized(tas_contract)
    lazy = dask_array.from_array(ds["tas"].values, chunks=(12, -1, -1)).map_blocks(read)
    ds["tas"] = ds["tas"].copy(data=lazy)
    write(ds, tas_contract, tmp_path)
    assert len(reads) == 2  # two chunks of 12 months, each read once


@pytest.mark.parametrize(
    ("shape", "per"),
    [
        ((24, 8, 16), 24),  # small: one chunk
        ((24, 720, 1440), 2),  # 4.1 MB a step: two steps make 4 MiB
        ((12, 19, 720, 1440), 1),  # 79 MB a step: one step is enough
        ((8760, 720, 1440), 137),  # hourly for a year: 64 chunks at most
        ((0, 4, 4), 1),
    ],
)
def test_steps_per_chunk(shape, per):
    da = xr.DataArray(dask.array.zeros(shape, chunks=-1), dims=("time", *"zyx"[-len(shape) + 1 :]))
    assert steps_per_chunk(da, "time", 4) == per
    if shape[0]:
        chunks = -(-shape[0] // per)
        assert chunks <= MAX_CHUNKS
        assert chunks == 1 or 4 * per * da.size // shape[0] >= MIN_CHUNK_BYTES


@pytest.mark.usefixtures("awiesm3_steps")
def test_dask_chunks_match_the_files_chunks(make_xios, tmp_path, monkeypatch):
    """netCDF chunks spanning several Dask chunks are rewritten once per Dask chunk: 74 s
    instead of 4 s for 400 MB on Levante. Two steps a chunk here, input one step a chunk."""
    monkeypatch.setattr(write_module, "MIN_CHUNK_BYTES", 2 * 8 * 16 * 4)
    p, result = produce("tas", make_xios)
    ds = result.dataset.chunk({"time": 1})
    seen = []
    real = xr.Dataset.to_netcdf

    def spy(self, *args, **kwargs):
        seen.append(self["tas"].chunks[0])
        return real(self, *args, **kwargs)

    monkeypatch.setattr(xr.Dataset, "to_netcdf", spy)
    written = write(ds, p.contract, tmp_path)
    assert set(seen[0]) == {2}
    with netCDF4.Dataset(written.path) as nc:
        assert nc["tas"].chunking() == [2, *nc["tas"].shape[1:]]


@pytest.mark.usefixtures("awiesm3_steps")
def test_cell_measures_and_the_external_variable(make_xios, tmp_path):
    # From esgvoc's branded variable (the vendored table has it empty); areacella isn't in the
    # file, so CF wants it in external_variables.
    p, result = produce("tas", make_xios)
    written = write(result.dataset, p.contract, tmp_path)
    with netCDF4.Dataset(written.path) as nc:
        assert nc["tas"].cell_measures == "area: areacella"
        assert nc.external_variables == "areacella"


@pytest.mark.usefixtures("awiesm3_steps")
def test_coordinates_are_written_as_double(make_xios, tmp_path):
    """Regression (real AWI-ESM3 ta, Levante): XIOS stores pressure_levels as float32, that
    storage type stayed in plev's encoding, and the official checker refused the float plev."""
    p, result = produce("ta", make_xios)
    plev = result.dataset["plev"].copy()
    plev.encoding["dtype"] = "float32"
    written = write(result.dataset.assign_coords(plev=plev), p.contract, tmp_path)
    with netCDF4.Dataset(written.path) as nc:
        assert nc["plev"].dtype == np.float64
        assert nc["lat"].dtype == np.float64


@pytest.mark.usefixtures("awiesm3_steps")
def test_a_dask_chunk_holding_several_file_chunks_is_not_cut(make_xios, tmp_path, monkeypatch):
    """Regression (real AWI-ESM3 ta, Levante): a year file is one Dask chunk of 67 MiB; cut into
    one-step chunks for the write, one input chunk fed 12 tasks (a fan-out warning). Its
    boundaries fall on on-disk ones, so it is written as it is."""
    monkeypatch.setattr(write_module, "MIN_CHUNK_BYTES", 8 * 16 * 4)  # one step a chunk
    p, result = produce("tas", make_xios)
    ds = result.dataset.chunk({"time": 12})
    seen = []
    real = xr.Dataset.to_netcdf

    def spy(self, *args, **kwargs):
        seen.append(self["tas"].chunks[0])
        return real(self, *args, **kwargs)

    monkeypatch.setattr(xr.Dataset, "to_netcdf", spy)
    written = write(ds, p.contract, tmp_path)
    assert seen[0] == (12, 12)
    with netCDF4.Dataset(written.path) as nc:
        assert nc["tas"].chunking() == [1, *nc["tas"].shape[1:]]
