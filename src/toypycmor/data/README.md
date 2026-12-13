# Vendored data

## CMIP7 CMOR tables

From [WCRP-CMIP/cmip7-cmor-tables](https://github.com/WCRP-CMIP/cmip7-cmor-tables), tag `DR-1.2.2.6-v1.0.1`
(data request content v1.2.2.6, tables dated 2026-11-19), BSD-3-Clause (`cmip7_cmor_tables/LICENSE`). Files copied
unchanged from `tables/`:

| File | sha256 |
|------|--------|
| `CMIP7_atmos.json` | `b896c2db8a8f320b0e3bae22d8687973d9cbd7d77ecffdce77d40e98cd9a8a2d` |
| `CMIP7_coordinate.json` | `04c2eb9e421821f415ff2bb63a18eb0476e4a02c905669f0f008d62e28fbdb12` |
| `LICENSE` | `2fb09b30c2ac4171e697ffbbb7009f86c4237345fd0d63b1daded9d38c32c0eb` |

Only the realms the acceptance cases need are here. To add one, copy `tables/CMIP7_<realm>.json` from the same tag
and add its checksum. To move to a new tag, replace all files together and update `CMOR_TABLES_TAG` in
`__init__.py` and this table; `tests/test_vendored_tables.py` checks the checksums.
