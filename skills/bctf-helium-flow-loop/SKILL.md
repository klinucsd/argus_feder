---
name: bctf-helium-flow-loop
description: "Query the BCTF helium flow-loop experiment from ORNL (HFLE, Helium Flow Loop Experiment): thermal-hydraulic tests of helium gas cooling at about 4 MPa in a round test tube, unheated and heated, delivered to FEDER by the BCTF (blanket and coolant thermofluids) collaborative. Each test has the provider's processed results (friction factor and Reynolds number, pressure drop, heat transfer coefficient, Nusselt number, heat input, wall and inlet/outlet temperatures) and the raw sensor log (pressures, temperatures, thermocouples, mass flow, heater power). Use for questions about helium cooling, gas-cooled first wall or blanket heat removal, friction factor or heat transfer versus Reynolds number, pressure drop and pumping power, or raw versus processed thermal-hydraulic data and their provenance. NOT for liquid-metal, molten-salt or MHD flows, which this data does not cover, and NOT for tokamak plasma data."
license: Apache-2.0
compatibility: standard library only; runs in the image, on Colab, or locally
metadata:
  version: "1.0"
---

# bctf-helium-flow-loop -- ORNL helium flow-loop thermal-hydraulic tests

```python
import sys, os
sys.path.insert(0, os.path.expanduser("~/.deepagents/agent/skills/bctf-helium-flow-loop"))
import bctf_hfle as hf
```

## The rules, in one place

1. Call `hf.info()` first. It returns the dataset record, the test sequences, the test counts, the issue counts and the scope note. Quote counts, the working fluid, the test section and the scope from it, never from memory.
2. State the scope with every answer: the fluid, the test section and the conditions that `info()` reports. When a question asks about another fluid, a Hartmann number, MHD or another geometry, say plainly that this data does not cover it, then answer the part it does cover.
3. Use the processed values for per-test numbers: `friction()`, `heat_transfer()`. They are the provider's averages and include bias corrections. Use `raw()` and `raw_vs_processed()` to show raw data or to compare the two; never recompute a published number from raw data and present it as the published one.
4. Every result carries `units` (the delivered column name and the unit it states) and `definitions`. Most derived quantities are not defined in the delivery. Say so when you use them: for example, do not call f a Darcy or a Fanning friction factor, and do not say whether a del_ column is a standard deviation or an uncertainty.
5. Anything FEDER derived is labelled. `heat_flux_w_m2` and every `pumping_power()` column are FEDER's calculations; `pumping_power()` also returns its `method` and its density `assumption`. Quote the method and the assumption with the number.
6. Known problems are in `hf.issues()`. They are FEDER's review findings, put to the provider and not yet answered. Attribute them to FEDER, report them as open, and never correct a value yourself. Check the issues that touch any number you quote: `hf.issues(text="...")`.
7. Columns ending `_tc` come from wall thermocouples and `_luna` from the fibre-optic probe. Columns ending `_unlabelled` come from a sequence whose files name neither; keep them separate and say why.
8. Pass lists of sequences in one call. Never loop one test at a time for per-test tables.
9. Cite with `hf.citation()`. The delivery has no DOI or licence; say so rather than inventing one.

## What this is

A sequence is one run of tests on one day under one condition (heated or not, heater voltage, repeat number); `hf.sequences()` lists them. A test is one acquisition within a sequence. Test00 of each sequence is a zero test (no flow, no heating) and has no processed row. TestStartUp, where present, is a start-up transient with no processed row.

Data served:
- `friction()`: per processed test, f and f*, Re and Re*, their del_ columns, and the pressure-loss table: mass flow, P, T, measured and test-section pressure drop (`dp_ts_pa` is the provider's bias-corrected one), tee, expansion and contraction losses, lengths and diameters.
- `heat_transfer()`: per heated test, htc and Nu (TC, LUNA or unlabelled), Re, heat input, loss and heater setting, inlet and outlet temperatures, wall temperatures, geometry, and FEDER's `heat_flux_w_m2`.
- `pumping_power()`: per processed test, FEDER's hydraulic power through the test section from the delivered mass flow and pressure drop.
- `raw(sequence_id, test, channels)`: every sample of one test's raw log. `raw_channels()` lists the channels and their units.
- `raw_vs_processed(sequence_id, test)`: one test's processed values, as delivered, beside summary statistics of its raw channels.
- `luna_profile()`: the wall temperature along the heated length, where it was delivered.
- `files()`: every delivered file with its role (raw, processed, figure, datalog, documentation), size, sha256 and a download URL; `loaded` says whether its content is in the database.
- `variables(file)`: every delivered column name, its view column, unit, and the provider's definition where one exists.

## Questions and the call that answers them

```python
info = hf.info()                                        # scope, sequences, counts, issues
seq = hf.sequences()

# Friction factor versus Reynolds number, all processed tests
fr = hf.friction(["re", "del_re", "f", "del_f", "f_star", "re_star"])
unheated = hf.friction(["re", "f"], where={"heated": False})
fast = hf.friction(["re", "f", "dp_ts_pa"], where={"re": (1e5, None)})

# Heat transfer versus Reynolds number, heated tests
ht = hf.heat_transfer(["re", "htc_tc_w_m2c", "htc_luna_w_m2c", "nu_tc", "nu_luna",
                       "htc_unlabelled_w_m2c", "nu_unlabelled", "q_in_w"])
flux = [r["heat_flux_w_m2"] for r in ht["rows"]]        # FEDER-derived, see ht["derived"]

# Pumping power for a given mass flow
pp = hf.pumping_power()
pp["method"], pp["assumption"]                          # quote both with any number

# Raw data and its processed version, for one test
t = hf.tests([seq[0]["sequence_id"]], processed_only=True)[0]
rv = hf.raw_vs_processed(t["sequence_id"], t["test"])
rv["processed"]                                         # file, delivered column, value
rv["raw_summary"]                                       # per channel: mean, median, trimmed mean, std, min, max
raw = hf.raw(t["sequence_id"], t["test"], ["massFlow_He (g/s)", "dP-TS (kPa)"])

# Where the files are, and what is known to be wrong
lvm = hf.files(role="raw", extension="lvm")
known = hf.issues(severity="major")
about_flow = hf.issues(text="mass flow")
```

To plot, draw from the returned rows with matplotlib. Show the del_ columns as error bars only after saying they are undefined in the delivery. Colour by sequence, and mark heated and unheated sequences differently.

## Raw versus processed

The provider produced the processed tables with in-house scripts that were not delivered, and applied bias corrections that are not given. So:
- A raw channel and a processed column with similar names are not guaranteed to be the same quantity. The mass-flow pairing of each processed row with its test was checked at load (`tests()` returns both numbers). Any other pairing is your comparison; say so.
- Raw mass flow has isolated one-sample spikes in many files. Compare the processed value with the raw trimmed mean, not the plain mean.

## Functions

| call | returns |
|---|---|
| `info()` | dataset record, scope, sequences, test counts, issue counts, files by role |
| `citation()` | provider, documentation, catalogue record, contact; doi is None |
| `sequences()` | the test sequences |
| `tests(sequence_ids, processed_only)` | acquisitions, their files, processed row and mass-flow pairing check |
| `friction(columns, where, order_by)` | `rows`, `n`, `units`, `definitions` |
| `heat_transfer(columns, where, order_by)` | `rows` (with `heat_flux_w_m2`), `n`, `units`, `derived`, `definitions` |
| `pumping_power(where)` | `rows`, `n`, `method`, `assumption` |
| `raw_channels()` | channel, column, unit |
| `raw(sequence_id, test, channels)` | every sample of one test |
| `raw_vs_processed(sequence_id, test, channels)` | processed values, raw summaries, pairing check, note |
| `luna_profile(sequence_id, test)` | wall temperature along the heated length, `note` |
| `files(sequence_ids, role, extension, name_like)` | delivered files with sha256 and download URL |
| `variables(source_file)` | delivered names, view columns, units, definitions and who wrote each note |
| `issues(ids, severity, text)` | FEDER's review findings and their status |

`where` is `{column: (lo, hi)}`, with `None` for an open side, `{column: value}`, or `{column: [values]}`, on any column of the view, including `sequence_id`, `heated`, `sequence_date` and `test_no`.

Errors are named:
- `UnknownName` for a column, channel, file, sequence or test that does not exist; the message lists what does;
- `LakehouseError` for the service, including an expired FDP token. This dataset is public: it needs no token, but a token that is present and expired is refused until renewed with `%fdp_login`.
