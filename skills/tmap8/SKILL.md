---
name: tmap8
description: "Run TMAP8, Idaho National Laboratory's tritium transport code, to model the tritium fuel cycle of a magnetic-fusion (MFE) power plant: startup inventory, in-process (holdup) inventory of each processing block, doubling time, and the tritium breeding ratio (TBR) needed for tritium self-sufficiency, for a generic plant or with the user's own burn fraction, residence times, efficiencies and fusion power. Use for questions about tritium inventory, tritium fuel cycle, tritium self-sufficiency, startup or reserve inventory, doubling time, or running a TMAP8 input file. Installs TMAP8 by itself on first use. NOT for measured tritium or deuterium retention in samples, and not for inertial-fusion plants."
license: Apache-2.0
compatibility: Linux x86-64 with internet access; standard library only
metadata:
  version: "1.0"
---

# tmap8 -- tritium fuel-cycle modelling with TMAP8

```python
import sys, os
sys.path.insert(0, os.path.expanduser("~/.deepagents/agent/skills/tmap8"))
import tmap8
```

TMAP8 installs itself the first time a function needs it: a download of about 3 GB, usually a minute or more. Later calls in the same session start at once. Call the function you need; there is no separate install step.

## The rules, in one place

1. Results are model output, not measurements. Say so, and name the code and version from `tmap8.version()`.
2. The model is the generic plant of Abdou et al. (2021): ten processing blocks plus storage, running without interruption. Anything the user does not specify keeps the value in TMAP8's example. List what you changed (`changed`) and say the rest are example values (`kept_at_example_value`), not a design.
3. The example TBR was chosen by TMAP8's authors to produce a chosen doubling time; it is not a design value. When the user gives no TBR, ask the model for the TBR that a doubling time requires (`target_doubling_years`), or show results over a range of TBR.
4. State the definition with each number, from `definitions` in the result. Published doubling times use differing definitions, so do not compare them with these without checking theirs.
5. Startup inventory depends strongly on the burn fraction, the fuelling efficiency, the processing times and the reserve. For a loosely specified plant, vary these and report the range as well as one case.
6. `NotSelfSufficient` is a finding, not a failure: report that such a plant cannot sustain itself.
7. Quote `tmap8.citation()` with any result.

## Questions and the call that answers them

```python
# What can be set: name, example value, unit, meaning
for r in tmap8.parameters():
    print(r["name"], r["example_value"], r["unit"], "-", r["meaning"])

# A generic plant, asking which TBR a 5-year doubling time requires
a = tmap8.fuel_cycle(target_doubling_years=5, label="generic")
print(a["startup_inventory_kg"], a["holdup_total_kg"], a["doubling_time_years"], a["TBR"])
print(a["holdup_by_block_kg"])

# The user's plant: fusion power, burn fraction, TBR, a slower isotope separation
b = tmap8.fuel_cycle({"tritium_burn_fraction": 0.02, "TBR": 1.15,
                      "residence9": 6 * 3600}, fusion_power_mw=1500, label="user_plant")

# How the answer moves with one parameter
for bf in (0.01, 0.02, 0.05):
    try:
        r = tmap8.fuel_cycle({"tritium_burn_fraction": bf, "TBR": 1.1},
                             label="burn_%g" % (bf * 100))
        print(bf, r["startup_inventory_kg"], r["holdup_total_kg"], r["doubling_time_years"])
    except tmap8.NotSelfSufficient as e:
        print(bf, e)
```

Each call takes several seconds. Give each case its own `label`; its files go to `tmap8_runs/<label>/` in the working folder.

## What fuel_cycle() returns

| key | meaning |
|---|---|
| `startup_inventory_kg` | smallest initial storage that never lets storage fall below the reserve |
| `reserve_inventory_kg` | `reserve_days` of fuelling times `reserve_fraction` |
| `lowest_storage_kg`, `lowest_storage_day` | the tightest point of the run |
| `holdup_total_kg`, `holdup_by_block_kg` | tritium in the ten processing blocks at the end of the run, storage excluded |
| `doubling_time_years` | when storage reaches twice the startup inventory; `None` if not within `years` |
| `years_until_a_second_plant_can_start` | when storage reaches the startup inventory plus the reserve |
| `TBR`, `TBR_solved_for` | the breeding ratio used, and whether it was solved for |
| `burn_rate_kg_per_day`, `fusion_power_mw`, `fuelling_rate_kg_per_day` | operating point |
| `definitions`, `parameters`, `changed`, `kept_at_example_value` | what the numbers mean and rest on |
| `timeseries_csv`, `result_json` | every block's inventory over time, for plots; the full result |

Options: `reserve_days` (default 1), `reserve_fraction` (default 0.25), `years` simulated (default 30), `out_dir`.

The run uses smaller time steps than TMAP8's example file, whose steps grow past a year and put the storage inventory off by tens of kilograms.

## Other TMAP8 models

`tmap8.run_input(path, overrides=["Executioner/end_time=100"])` runs any TMAP8 input file you or the user wrote, in that file's folder, and returns the log path.

## Errors

- `ValueError`: an unknown parameter or a value out of range.
- `tmap8.NotSelfSufficient`: the plant never recovers the tritium it uses.
- `tmap8.TMAP8Error`: TMAP8 stopped; the message is TMAP8's own.
- `container_tool.InstallError`: TMAP8 could not be installed (network, disk). Report it; do not substitute an estimate for the model.
