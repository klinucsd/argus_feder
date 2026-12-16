---
name: itpa-disruption-db
description: "Query the ITPA Disruption Database (IDDB, also called the ITER/ITPA disruption database): a cross-machine, multi-tokamak database of disruptions on one common schema, one row per disruption with values at the moment of disruption, from tokamaks such as JET, Alcator C-Mod, DIII-D, NSTX, MAST, ASDEX Upgrade, JT-60U, TCV and ADITYA. It has three tables: general variables, impurity injection (disruption mitigation, massive gas injection) and halo currents, filtered by machine, shot and reference time (t_D or the time of maximum current-quench rate). Use for questions naming ITPA or IDDB, cross-machine scaling laws or regressions of disruption quantities across many tokamaks, halo-current magnitudes, or mitigation injection parameters. NOT for the DIII-D or C-Mod disruption indexes: comparing those two indexes with each other (their parameters, shot counts or labels), and the time series of a single DIII-D or C-Mod shot, belong to the DIII-D and C-Mod disruption skills."
license: Apache-2.0
compatibility: standard library only; runs in the image, on Colab, or locally
metadata:
  version: "1.0"
---

# itpa-disruption-db -- the ITPA Disruption Database

```python
import sys, os
sys.path.insert(0, os.path.expanduser("~/.deepagents/agent/skills/itpa-disruption-db"))
import itpa_iddb as iddb
```

## The rules, in one place

1. Call `iddb.index_info()` first. It returns the release, the machines and their entry counts, and the citation. Quote counts from it, never from memory.
2. Ask for one of the three tables: `entries(table="general" | "injection" | "halo")`.
3. Filter on a reference time with `ref="timed"` (t_D) or `ref="timedidtmax"`. Machine clocks differ, so give one window per machine.
4. Pass lists of machines and shots in one call. Never loop one shot at a time.
5. `UnitInconsistent` is an answer, not an obstacle. Some machines break the documented unit for some variables; `iddb.unit_caveats()` lists them. Exclude that machine, or account for the unit and pass `accept_unit_caveats=True`, and say which you did.
6. These are submitted disruptions, not a sample of each machine. A rate or fraction describes the submissions only.
7. Report provenance. `filled_from_submissions` names values that came from a submission file rather than the release, and `quality_flags` names known issues. Mention both when they touch the numbers you quote.
8. Quote `iddb.citation()` with any result.

## What this is

One row per disruption, from the machines that submitted to the database. Each
value is taken at or around the moment of disruption. There are no time
series. For the time evolution of a DIII-D or C-Mod shot, use the DIII-D or
C-Mod disruption index.

`index_info()` returns:

- the release and its source (`version`, `source`, `source_file`);
- `machines`: per machine, the entry count, how many are in the release, how
  many have a disruption time, and the shot range;
- `citation`, `coverage_note` and `unit_caveats`.

Machines can be named in plain words, such as "DIII-D", "C-Mod", "ASDEX
Upgrade" or "JT-60U". Rows carry the database's own codes in `machine`;
`machine_code(name)` translates a name into a code.

## The three tables

The database defines its variables in three groups, and `entries()` serves each
as a table. `variables(table)` lists each table's variables with unit, type,
description and whether submission required it.

| table | holds |
|---|---|
| `general` | the base variables: plasma current, geometry, safety factor, betas, energies, disruption cause and timing |
| `injection` | impurity injection for mitigation: injector type and geometry, gas species, quantities, assimilation |
| `halo` | halo current: peak halo current, its time, toroidal peaking, plasma current at that time |

Every table also carries `tok`, `timed` and `timedidtmax`, so any of them can be
filtered on either reference time.

```python
info = iddb.index_info()
machines = [m["machine"] for m in info["machines"][:2]]      # resolved at runtime

# The reference-time range of each machine, before choosing windows
rows = iddb.entries(machines=machines, ref="timed", columns=["timed"])

# One window per machine, on t_D
lo_hi = {}
for m in machines:
    t = sorted(r["timed"] for r in rows if r["machine"] == m)
    lo_hi[m] = (t[len(t) // 4], t[3 * len(t) // 4])          # an example window
general = iddb.entries(machines=machines, ref="timed", t_min=lo_hi,
                       columns=["timed", "ipd", "q95d", "caused"])

# Mitigation and halo tables
injection = iddb.entries(table="injection", columns=["injtype1", "speciesmaj1", "npart1"])
halo = iddb.entries(table="halo", ref="timedidtmax", t_min=0.0,
                    columns=["ihmax", "timeihm", "tpfatmax"])
```

Each row has these keys:
- `machine`, `shot`, `in_release`;
- the requested columns;
- `filled_from_submissions` and `quality_flags`.

`shots=[...]` restricts to given shots. Shot numbers are per machine, so pass
`machines` as well.

## Where the values come from

The released table is not the whole database. The per-machine submission files
hold values the release lacks, and some records it dropped. Both are served:

- `in_release` is false for a record that exists only in a submission file.
- `filled_from_submissions` lists the variables of that row filled from a
  submission file because the release had no value.
- `quality_flags` lists known issues of the row: a realigned row, a value lost
  in the release's export, a unit inconsistency, submissions that disagree.
- `iddb.quality(machines, shots)` gives the detail behind each flag.
- `iddb.conflicts(machines, shots)` lists values where a submission file
  disagrees with the release. The release value is the one served.

## The unit trap

The variable list documents one unit per variable. For some machines, some
variables are recorded in a different unit, and the values look plausible. A
cross-machine table, ratio or fit on them is silently wrong.

`iddb.unit_caveats()` returns those (machine, variable) pairs with a note.
`entries()` raises `UnitInconsistent` when such a column is asked for on such a
machine. Either leave that machine out, or establish the unit and pass
`accept_unit_caveats=True`. Say in the answer which you did, because the
database does not resolve it.

## The population trap

Each machine submitted the disruptions it chose. Nothing here says how often a
machine disrupts, which cause is most common on it, or how two machines'
disruption rates compare. Counts describe the submissions. Rows without a
reference time drop out of any filter on that time; when you quote a count
after such a filter, say how many rows it excluded.

## Functions

| call | returns |
|---|---|
| `index_info()` | release, source, machines with counts, citation, caveats |
| `citation()` | the reference to quote |
| `variables(table=None)` / `variable_info(name)` | the dictionary: unit, type, description, required |
| `entries(machines, shots, table, ref, t_min, t_max, columns, accept_unit_caveats, limit)` | rows of one table |
| `unit_caveats()` | (machine, variable) pairs that break the documented unit |
| `quality(machines, shots, issue)` | known issues per row |
| `conflicts(machines, shots)` | submission values that disagree with the release |
| `machine_code(name)` | the database's code for a machine name |

Errors are named:
- `UnknownName` for a machine, table, reference time or variable the database does not have, with a pointer to where it is;
- `UnitInconsistent` as above;
- `ValueError` for a time window given without a reference time.
