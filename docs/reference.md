# Reference: run files, rule sets, checks and built-in steps

Generated from the code: don't edit by hand. After changing a key, a check or a step, run
`uv run python -m toypycmor.reference > docs/reference.md`; `tests/test_reference.py`
fails until you do. Model steps (`module:function` in a rule) live with the model, for
AWI-ESM3 in `examples/awiesm3/awiesm3/steps.py`. How it all works: DESIGN.md; a walk
through the examples: docs/tutorial.md.

## Run file

What changes with every run. Paths are relative to the run file. Unknown keys are errors,
and every problem in a file is reported at once, with the path of its key.

### Top level

| Key | Type | Default | What it is |
|-----|------|---------|------------|
| `identity` | mapping | **required** | Who and what made the output, the same for every rule of the run (keys under `identity`). |
| `model` | mapping | - | How the model wrote its output (keys under `model`). |
| `input` | mapping | - | Where the input files are (keys under `input`). Needed by `diagnose` and `cmorize`. |
| `output` | mapping | - | Where the CMIP7 files go (keys under `output`). Needed by `cmorize`. |
| `rule_set` | str | - | The rule set file, relative to the run file. Or leave it out and write the rule set's keys (`grid`, `input_pattern`, `fragments`, `rules`) in the run file; not both. |
| `select` | list of str | - | The rules to run when the command line names none. Default: all of them. |
| `grid` | mapping | - | As in the rule set, when it is written in the run file. |
| `input_pattern` | str | - | As in the rule set, when it is written in the run file. |
| `fragments` | mapping | - | As in the rule set, when it is written in the run file. |
| `rules` | mapping | - | As in the rule set, when it is written in the run file. |

### `identity`

| Key | Type | Default | What it is |
|-----|------|---------|------------|
| `activity_id` | str | **required** | The activity, `CMIP`. |
| `institution_id` | str | **required** | The institution, `AWI`. |
| `source_id` | str | **required** | The model, `AWI-ESM3-5-2-cc-LR`. |
| `experiment_id` | str | **required** | The experiment, `piControl`. |
| `variant_label` | str | **required** | Realization, initialization, physics and forcing indices, `r1i1p1f1`. |
| `mip_era` | str | `CMIP7` | The MIP era. |
| `nominal_resolution` | str | - | The model's nominal resolution, `100 km`. Optional to load, required to write. |
| `license_id` | str | - | The data license, `CC-BY-4.0`. Optional to load, required to write. |
| `parent` | mapping | - | The run this one branched from. Required when the experiment has a parent. |

### `model`

| Key | Type | Default | What it is |
|-----|------|---------|------------|
| `accumulation_period` | str | - | How long the model accumulates radiation and precipitation before each output: the time step times the output frequency (`1 hour`). `deaccumulate` divides by it. |
| `finished_config` | str | - | The run's esm-tools `finished_config.yaml`, relative to the run file. Its `general.initial_date` .. `final_date` give `input.years` when those are not set; `diagnose` and `cmorize` warn when the years or the period disagree with it. |

### `input`

| Key | Type | Default | What it is |
|-----|------|---------|------------|
| `directory` | str | **required** | Folder of the model's output files, relative to the run file. |
| `years` | list of int | - | First and last year to read, `[2000, 2009]`. Without them, the years of `model.finished_config`; with neither, the run file is refused, so a missing first or last year can't go unnoticed. Years the files don't have are an error. |
| `units` | str | - | The model's units table as `module:name` (`awiesm3.units:XIOS`): units for variables whose files have none. Never replaces units a file has. |
| `time_stamps` | str | - | Where in its period each time value sits, `start`, `middle` or `end`, for files without time bounds. Needed only when a value falls on a period boundary (2000-02-01 for monthly data), which could be either end; files with bounds don't need it. |

### `output`

| Key | Type | Default | What it is |
|-----|------|---------|------------|
| `root` | str | **required** | Folder the CMIP7 directory tree is written under, relative to the run file. |
| `time_units` | str | - | Units of the output time axis. Default `days since 1850-01-01`. |
| `years_per_file` | int | - | Years in each output file, a positive integer. Files start at multiples of it (10: 1850-1859, 1860-1869, ...; the first and last may be shorter). Default: one file for the run's years. Needs known years (`input.years` or `model.finished_config`). |

## Rule set

What stays the same for a model setup: a file named by the run file's `rule_set`, or the
same keys written in the run file. Step parameters are listed with each step under Steps.

### Top level

| Key | Type | Default | What it is |
|-----|------|---------|------------|
| `grid` | mapping | - | The default grid of every rule (keys under `grid`); a rule may set its own on top. Needed unless every rule has its own. |
| `input_pattern` | str | - | Regular expression for input file names; `{variable}` stands for the input's variable name. An input may give its own `pattern`. The named groups `first` and `last` (`(?P<first>\d{4})-(?P<last>\d{4})`) give the years a file holds, so files outside the years being run are not opened. |
| `fragments` | mapping | - | Named step lists, name to list of steps; a rule includes one with `use: name`. |
| `rules` | mapping | - | The rules, rule name to rule (keys under `rules.<name>`). |

### `grid`

| Key | Type | Default | What it is |
|-----|------|---------|------------|
| `label` | str | **required** | The CMIP7 grid label, `g271`; checked against the vocabularies. |
| `type` | str | `regular` | `regular` (latitude and longitude dimensions) or `unstructured` (one cell index `i` with latitude, longitude and cell vertices on it); checked against the type the vocabularies register for the label. |
| `description` | str | empty | Free text, written to the file's `grid` attribute. |

### `rules.<name>`

| Key | Type | Default | What it is |
|-----|------|---------|------------|
| `compound_name` | str | **required** | The CMIP7 compound name, `atmos.tas.tavg-h2m-hxy-u.mon.glb`. Its table entry gives the units, attributes and dimensions of the output. |
| `inputs` | mapping or list | **required** | The named inputs: name to the units the rule expects (`{tisr: J m-2}`), name to an input entry (keys under `rules.<name>.inputs.<input>`), or a list of names. |
| `steps` | list | - | The steps, in order. Each is a built-in step's name, a model step as `module:function`, `{name: parameters}` for a step with parameters, or `{use: fragment}`. Leave it out (or `[]`) while drafting: `diagnose` then lists what the input lacks; `cmorize` refuses. |
| `grid` | mapping | - | Grid keys for this rule, on top of the rule set's `grid`. |
| `processing` | mapping | - | Processing choices (keys under `rules.<name>.processing`). |

### `rules.<name>.inputs.<input>`

| Key | Type | Default | What it is |
|-----|------|---------|------------|
| `units` | str | - | The units the rule expects the raw data in; a file in other units is refused. |
| `pattern` | str | - | Regular expression for this input's file names, instead of the rule set's `input_pattern`. |
| `variable` | str | - | The variable's name in the files, when it differs from the input's name. |

### `rules.<name>.processing`

| Key | Type | Default | What it is |
|-----|------|---------|------------|
| `frequency_tolerance` | float | `0.15` | Relative tolerance when comparing the time spacing with the frequency: 0.15 lets 28-31-day months count as monthly. |
| `output_dtype` | str | - | The data type of the written variable. Default `float32`. |

## Checks

Scopes: `input` expectations about the raw data, checked before any step; `output` what the written file must satisfy, checked after every step; `file` only on the written file, checked when it is reopened.

| Check | Scope | Passes when |
|-------|-------|-------------|
| `bounds_shape_valid` | output | Every bounds variable of a 1-D coordinate has shape (n, 2) (cc-plugin-wcrp VAR004); cell |
| `bounds_values_consistent` | output | Each coordinate value lies within its own bounds (cc-plugin-wcrp VAR012). |
| `coordinate_attrs_correct` | output | Each dimension coordinate exists with the table's standard_name, units, axis, positive. |
| `coordinate_values_in_range` | output | Coordinate values lie within the table's valid_min/valid_max (lat -90..90, lon 0..360). |
| `coordinates_attr_consistent` | output | The output variable's 'coordinates' attribute names only variables that exist. |
| `coordinates_monotonic` | output | Coordinates are strictly monotonic in the table's stored_direction (wcrp VAR005). |
| `dimensions_correct` | output | The output role's dimensions are the table's, in CF order (time, level, lat, lon; on an |
| `fill_value_set` | output | The output variable's _FillValue and missing_value are both the table's missing value |
| `frequency_matches` | output | The time axis is regular, without gaps or duplicates, at the compound name's frequency. |
| `global_attributes_match` | file | The global attributes describe this contract (valid terms can still be the wrong ones). |
| `global_attributes_valid` | file | esgvoc accepts the global attributes: all required ones present, every term known. |
| `input_units_match` | input | Inputs with expected units carry those units. |
| `inputs_present` | input | Every named input's variable is in the raw data. |
| `output_present` | output | The output variable exists under its CMOR name. |
| `scalar_coordinates_correct` | output | Scalar coordinates (height 2 m) exist with the table's value and attributes. |
| `spatial_bounds_present` | output | Latitude and longitude have float64 bounds variables, when the table requires bounds |
| `time_bounds_present` | output | The time coordinate has a CF bounds variable, when the table requires bounds. |
| `time_method_matches` | output | The output role's values are taken over time as the table says: its ``cell_methods`` |
| `time_midpoint_correct` | output | Each time value is the midpoint of its bounds. |
| `units_correct` | output | The output role's units are the table's, spelled as the table spells them. |
| `units_known` | output | The variable in the output role has a units attribute. |
| `variable_attrs_correct` | output | standard_name, long_name, cell_methods (and positive) as in the table. |
| `vertical_levels_correct` | output | A coordinate with requested levels (plev19) has exactly those values, in that order. |

### bounds_shape_valid

Every bounds variable of a 1-D coordinate has shape (n, 2) (cc-plugin-wcrp VAR004); cell

- scope: output
- applies: always
- provided by: `set_spatial_bounds`, `set_time_bounds`
- invalidated by: -
- required by: -
- source: `src/toypycmor/checks/output.py`

### bounds_values_consistent

Each coordinate value lies within its own bounds (cc-plugin-wcrp VAR012).

- scope: output
- applies: always
- provided by: `set_spatial_bounds`, `set_time_bounds`
- invalidated by: -
- required by: -
- source: `src/toypycmor/checks/output.py`

### coordinate_attrs_correct

Each dimension coordinate exists with the table's standard_name, units, axis, positive.

- scope: output
- applies: always
- provided by: `set_coordinate_attributes`
- invalidated by: -
- required by: -
- source: `src/toypycmor/checks/output.py`

### coordinate_values_in_range

Coordinate values lie within the table's valid_min/valid_max (lat -90..90, lon 0..360).

- scope: output
- applies: always
- provided by: -
- invalidated by: -
- required by: -
- source: `src/toypycmor/checks/output.py`

### coordinates_attr_consistent

The output variable's 'coordinates' attribute names only variables that exist.

- scope: output
- applies: always
- provided by: `set_coordinate_attributes`
- invalidated by: -
- required by: -
- source: `src/toypycmor/checks/output.py`

### coordinates_monotonic

Coordinates are strictly monotonic in the table's stored_direction (wcrp VAR005).

- scope: output
- applies: always
- provided by: -
- invalidated by: -
- required by: `set_spatial_bounds`
- source: `src/toypycmor/checks/output.py`

### dimensions_correct

The output role's dimensions are the table's, in CF order (time, level, lat, lon; on an

- scope: output
- applies: always
- provided by: -
- invalidated by: -
- required by: `set_coordinate_attributes`, `set_time_bounds`, `set_time_midpoint`
- source: `src/toypycmor/checks/output.py`

### fill_value_set

The output variable's _FillValue and missing_value are both the table's missing value

- scope: output
- applies: always
- provided by: `set_variable_attributes`
- invalidated by: `time_mean`
- required by: -
- source: `src/toypycmor/checks/output.py`

### frequency_matches

The time axis is regular, without gaps or duplicates, at the compound name's frequency.

- scope: output
- applies: only when the contract needs it (`_has_spacing`); otherwise the result is `na`
- provided by: `time_mean`
- invalidated by: -
- required by: `set_time_bounds`
- source: `src/toypycmor/checks/output.py`

### global_attributes_match

The global attributes describe this contract (valid terms can still be the wrong ones).

- scope: file
- applies: always
- provided by: -
- invalidated by: -
- required by: -
- source: `src/toypycmor/checks/file.py`

### global_attributes_valid

esgvoc accepts the global attributes: all required ones present, every term known.

- scope: file
- applies: always
- provided by: -
- invalidated by: -
- required by: -
- source: `src/toypycmor/checks/file.py`

### input_units_match

Inputs with expected units carry those units.

- scope: input
- applies: only when the contract needs it; otherwise the result is `na`
- provided by: -
- invalidated by: -
- required by: `linear_combination`
- source: `src/toypycmor/checks/inputs.py`

### inputs_present

Every named input's variable is in the raw data.

- scope: input
- applies: always
- provided by: -
- invalidated by: -
- required by: `linear_combination`, `rename_to_output`
- source: `src/toypycmor/checks/inputs.py`

### output_present

The output variable exists under its CMOR name.

- scope: output
- applies: always
- provided by: `linear_combination`, `rename_to_output`
- invalidated by: -
- required by: `deaccumulate`, `scale_by`, `select_pressure_levels`, `set_coordinate_attributes`, `set_time_bounds`, `set_time_midpoint`, `set_variable_attributes`, `time_mean`
- source: `src/toypycmor/checks/output.py`

### scalar_coordinates_correct

Scalar coordinates (height 2 m) exist with the table's value and attributes.

- scope: output
- applies: only when the contract needs it (`_has_scalars`); otherwise the result is `na`
- provided by: `set_scalar_coordinates`
- invalidated by: -
- required by: `set_coordinate_attributes`
- source: `src/toypycmor/checks/output.py`

### spatial_bounds_present

Latitude and longitude have float64 bounds variables, when the table requires bounds

- scope: output
- applies: only when the contract needs it (`_has_spatial_bounds`); otherwise the result is `na`
- provided by: `set_spatial_bounds`
- invalidated by: -
- required by: -
- source: `src/toypycmor/checks/output.py`

### time_bounds_present

The time coordinate has a CF bounds variable, when the table requires bounds.

- scope: output
- applies: only when the contract needs it (`_has_time_bounds`); otherwise the result is `na`
- provided by: `set_time_bounds`
- invalidated by: `time_mean`
- required by: `set_time_midpoint`
- source: `src/toypycmor/checks/output.py`

### time_method_matches

The output role's values are taken over time as the table says: its ``cell_methods``

- scope: output
- applies: only when the contract needs it (`_has_time_method`); otherwise the result is `na`
- provided by: `time_mean`
- invalidated by: -
- required by: `set_variable_attributes`
- source: `src/toypycmor/checks/output.py`

### time_midpoint_correct

Each time value is the midpoint of its bounds.

- scope: output
- applies: only when the contract needs it (`_has_time_bounds`); otherwise the result is `na`
- provided by: `set_time_midpoint`
- invalidated by: `time_mean`
- required by: -
- source: `src/toypycmor/checks/output.py`

### units_correct

The output role's units are the table's, spelled as the table spells them.

- scope: output
- applies: always
- provided by: `convert_units`
- invalidated by: `deaccumulate`, `scale_by`
- required by: -
- source: `src/toypycmor/checks/output.py`

### units_known

The variable in the output role has a units attribute.

- scope: output
- applies: always
- provided by: `linear_combination`
- invalidated by: -
- required by: `convert_units`, `deaccumulate`, `scale_by`
- source: `src/toypycmor/checks/output.py`

### variable_attrs_correct

standard_name, long_name, cell_methods (and positive) as in the table.

- scope: output
- applies: always
- provided by: `set_variable_attributes`
- invalidated by: `time_mean`
- required by: -
- source: `src/toypycmor/checks/output.py`

### vertical_levels_correct

A coordinate with requested levels (plev19) has exactly those values, in that order.

- scope: output
- applies: only when the contract needs it (`_has_levels`); otherwise the result is `na`
- provided by: `select_pressure_levels`
- invalidated by: -
- required by: `set_coordinate_attributes`
- source: `src/toypycmor/checks/output.py`

## Steps

Kinds: `metadata` leaves the data variable's values alone; `data` may change the values, and stays lazy; `describe` leaves the values alone and describes the final result; belongs at the end.

| Step | Kind | What it does |
|------|------|--------------|
| `convert_units` | data | Convert the output variable to the table's units, spelled as the table spells them. |
| `deaccumulate` | data | Divide an amount accumulated over the period by its length in seconds: a rate. |
| `linear_combination` | data | Output = sum of factor × input; the inputs are dropped. |
| `rename_to_output` | metadata | Rename an input variable to the output name (2t -> tas). |
| `scale_by` | data | Multiply or divide the output variable by a constant that has units. |
| `select_pressure_levels` | data | Keep exactly the table's requested levels (plev19), in its order and units (Pa). |
| `set_coordinate_attributes` | describe | CF attributes on the coordinates, and the output's 'coordinates' list of scalars (and, |
| `set_scalar_coordinates` | describe | Add the table's scalar coordinates (height = 2 m) with their attributes. |
| `set_spatial_bounds` | describe | Latitude and longitude bounds halfway between points, all float64; latitude kept in ±90. |
| `set_time_bounds` | describe | Time bounds: the calendar period of each value (month start to next month start). |
| `set_time_midpoint` | describe | Move each time value to the midpoint of its bounds. |
| `set_variable_attributes` | describe | The table's standard_name, long_name, cell_methods and positive; _FillValue and |
| `time_mean` | data | Average to the compound name's frequency (daily -> monthly); drops the old time bounds. |

### convert_units

Convert the output variable to the table's units, spelled as the table spells them.

- kind: data
- requires: `units_known`
- provides: `units_correct`
- invalidates: -
- parameters: none
- source: `src/toypycmor/steps/builtin.py`

### deaccumulate

Divide an amount accumulated over the period by its length in seconds: a rate.

- kind: data
- requires: `output_present`, `units_known`
- provides: -
- invalidates: `units_correct`
- parameters (`Deaccumulate`):
  - `period`: `str | None`, default `None`
- source: `src/toypycmor/steps/builtin.py`

### linear_combination

Output = sum of factor × input; the inputs are dropped.

- kind: data
- requires: `input_units_match`, `inputs_present`
- provides: `output_present`, `units_known`
- invalidates: -
- parameters (`LinearCombination`): Written as a mapping of input to factor: ``{tisr: 1, tsr: -1}``. The first input's units are the result's, so the order is meaningful.
  - `terms`: `tuple[Term, ...]`, required
- source: `src/toypycmor/steps/builtin.py`

### rename_to_output

Rename an input variable to the output name (2t -> tas).

- kind: metadata
- requires: `inputs_present`
- provides: `output_present`
- invalidates: -
- parameters (`RenameToOutput`):
  - `input`: `str | None`, default `None`
- source: `src/toypycmor/steps/builtin.py`

### scale_by

Multiply or divide the output variable by a constant that has units.

- kind: data
- requires: `output_present`, `units_known`
- provides: -
- invalidates: `units_correct`
- parameters (`ScaleBy`):
  - `multiply_by`: `str | None`, default `None`
  - `divide_by`: `str | None`, default `None`
- source: `src/toypycmor/steps/builtin.py`

### select_pressure_levels

Keep exactly the table's requested levels (plev19), in its order and units (Pa).

- kind: data
- requires: `output_present`
- provides: `vertical_levels_correct`
- invalidates: -
- parameters: none
- source: `src/toypycmor/steps/builtin.py`

### set_coordinate_attributes

CF attributes on the coordinates, and the output's 'coordinates' list of scalars (and,

- kind: describe
- requires: `dimensions_correct`, `output_present`, `scalar_coordinates_correct`, `vertical_levels_correct`
- provides: `coordinate_attrs_correct`, `coordinates_attr_consistent`
- invalidates: -
- parameters: none
- source: `src/toypycmor/steps/builtin.py`

### set_scalar_coordinates

Add the table's scalar coordinates (height = 2 m) with their attributes.

- kind: describe
- requires: -
- provides: `scalar_coordinates_correct`
- invalidates: -
- parameters: none
- source: `src/toypycmor/steps/builtin.py`

### set_spatial_bounds

Latitude and longitude bounds halfway between points, all float64; latitude kept in ±90.

- kind: describe
- requires: `coordinates_monotonic`
- provides: `bounds_shape_valid`, `bounds_values_consistent`, `spatial_bounds_present`
- invalidates: -
- parameters: none
- source: `src/toypycmor/steps/builtin.py`

### set_time_bounds

Time bounds: the calendar period of each value (month start to next month start).

- kind: describe
- requires: `dimensions_correct`, `frequency_matches`, `output_present`
- provides: `bounds_shape_valid`, `bounds_values_consistent`, `time_bounds_present`
- invalidates: -
- parameters: none
- source: `src/toypycmor/steps/builtin.py`

### set_time_midpoint

Move each time value to the midpoint of its bounds.

- kind: describe
- requires: `dimensions_correct`, `output_present`, `time_bounds_present`
- provides: `time_midpoint_correct`
- invalidates: -
- parameters: none
- source: `src/toypycmor/steps/builtin.py`

### set_variable_attributes

The table's standard_name, long_name, cell_methods and positive; _FillValue and

- kind: describe
- requires: `output_present`, `time_method_matches`
- provides: `fill_value_set`, `variable_attrs_correct`
- invalidates: -
- parameters: none
- source: `src/toypycmor/steps/builtin.py`

### time_mean

Average to the compound name's frequency (daily -> monthly); drops the old time bounds.

- kind: data
- requires: `output_present`
- provides: `frequency_matches`, `time_method_matches`
- invalidates: `fill_value_set`, `time_bounds_present`, `time_midpoint_correct`, `variable_attrs_correct`
- parameters: none
- source: `src/toypycmor/steps/builtin.py`
