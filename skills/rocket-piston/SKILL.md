---
name: rocket-piston
description: "Query the Rocket-Piston ensemble from LLNL: 3D multi-rocket-piston simulations of inertial confinement fusion (ICF) implosions at the National Ignition Facility (NIF). Each run has scalar inputs (initial pressure, alpha heating, shocked mass, fuel adiabat, P2 swing and spherical-harmonic drive-asymmetry modes), scalar outputs (neutron yield, ion temperature, bang time, burn width, down-scatter ratio, hot-spot velocity, areal density rhoR, residual kinetic energy) and synthetic primary and down-scattered neutron images from three lines of sight. Use for questions about ICF, laser fusion or NIF implosion simulations, how implosion outputs depend on inputs, hot-spot velocity and drive asymmetry, neutron images, or finding simulations that match measured implosion outputs. NOT for tokamak or other magnetic-confinement data, which have their own skills."
license: Apache-2.0
compatibility: standard library only (numpy used for images when present); runs in the image, on Colab, or locally
metadata:
  version: "1.0"
---

# rocket-piston -- ICF implosion simulation ensemble

```python
import sys, os
sys.path.insert(0, os.path.expanduser("~/.deepagents/agent/skills/rocket-piston"))
import rocket_piston as rp
```

## The rules, in one place

1. Call `rp.info()` first. It returns the dataset record: title, version, DOI, license, run count, notes, citation, and `open_questions`. Quote counts and facts from it, never from memory.
2. Aggregate in the database. Use `count`, `describe`, `trend`, `correlations` and `nearest`; use `runs()` only to show example runs. Never pull every row to compute in Python.
3. Every result carries `units`. A unit is the one printed in the paper, transcribed by FEDER, and the provider has not confirmed it, so write it as "(unit as given in the paper)". When a column has an `open_question`, report its values on the stored scale, say that no unit can be given yet, and state the question. Do not attach the paper's unit and do not convert the values, not even conditionally ("if the stored values are ...").
4. Every `open_question` was raised by FEDER (`raised_by`), and the provider has not answered it. Attribute it to FEDER, never to the provider. Report it as open; do not settle it from the data.
5. A correlation describes this ensemble's sampling of inputs, not a causal effect. Before attributing an output to one input, compare runs at similar values of the dominant input with `where={...: (lo, hi)}` and say what changed.
6. These are simulations, not experiments. Matching measured outputs with `nearest()` finds simulated runs that resemble them. The answer is about those runs, not a claim about the shot.
7. Images are read from the publisher with `rp.images()`, at most 50 runs per call. Pick the runs first with `runs()` or `nearest()`.
8. Quote `rp.citation()` with any result.

## What this is

Each run is one simulated implosion, identified by `run_index`. A run has:

- inputs: drive and capsule parameters, and spherical-harmonic drive-asymmetry modes named `mode_l<l>_m<m>` (`mneg1` is m = -1);
- output scalars, listed by `rp.variables("output")`;
- neutron images: an array of shape (view, channel, y, x), three lines of sight by two energy channels. `rp.image_layout()` names the channels.

`rp.variables()` returns a list of dicts, one for every input, output and image channel:
- the provider's name (`source_name`) and the stored `column_name`;
- the paper's name and unit, with the source (`paper_name`, `paper_unit`, `paper_source`);
- how the names were matched (`name_match`), any `open_question`, and who raised it (`open_question_raised_by`);
- `n_distinct`, `min_value`, `median_value` and `max_value`.

`rp.column(name)` accepts a column name, the provider's name or the paper's name. It raises `UnknownName` with close matches when none fits.

Derived quantity: `velocity_magnitude`, the magnitude of the hot-spot velocity vector. Any function accepts it like a column.

## Questions and the call that answers them

```python
info = rp.info()                                    # record, notes, open questions

# Distribution of outputs, optionally over a subset of runs
d = rp.describe(["log10_yield", "ion_temperature"])
a = rp.describe(["fuel_adiabat"])["stats"]["fuel_adiabat"]
d_sub = rp.describe(["log10_yield"], where={"fuel_adiabat": (None, a["p25"])})

# Which inputs move an output, then how it changes across one input
c = rp.correlations("log10_yield")                  # every input, sorted by |r|
top = c["correlations"][0]["column"]
t = rp.trend(top, "log10_yield", bins=10)           # per bin: n, x range, y p10/p50/p90

# Holding the dominant input nearly fixed before judging another one
d0 = rp.describe([top])["stats"][top]
band = {top: (d0["p25"], d0["p50"])}                # an example band, from the data
c_band = rp.correlations("log10_yield", where=band)

# Example runs, e.g. the highest yield
best = rp.runs(["log10_yield", "ion_temperature"], order_by="log10_yield", limit=5)

# Simulations whose outputs resemble given values (here: the ensemble medians;
# for a measured shot, pass the user's values)
med = {c: s["p50"] for c, s in d["stats"].items()}
m = rp.nearest(med, k=20)

# Images of chosen runs, and the same runs' scalars by run_index
ids = [r["run_index"] for r in best["runs"][:2]]
imgs = rp.images(ids)                               # {run_index: array (view, channel, y, x)}
same = rp.runs(["log10_yield", "velocity_magnitude"], where={"run_index": ids})
```

Each `correlations()` row gives `r` and `r_with_abs`, the correlation with the input's absolute value. For a signed input, such as an asymmetry mode, the size can matter while the sign averages out; look at both.

`trend()` uses equal-count bins by default. Pass `equal_count=False` for equal-width bins. Each bin has `bin, n, x_min, x_max, x_median, y_mean, y_p10, y_p50, y_p90`.

`nearest()` measures distance in units of each target column's standard deviation over the whole ensemble. To judge how tightly the matching runs constrain an input, compare that input's spread among the matches with its spread in `rp.describe()`.

## Showing images

```python
import matplotlib.pyplot as plt
lay = rp.image_layout()
img = imgs[ids[0]]                                  # (view, channel, y, x)
fig, ax = plt.subplots(2, img.shape[0], figsize=(3 * img.shape[0], 6))
for v in range(img.shape[0]):
    for ch in range(img.shape[1]):
        ax[ch, v].imshow(img[v, ch], origin="lower")
        ax[ch, v].set_title("view %d, %s" % (v + 1, lay["channels"][ch]["paper_name"]))
        ax[ch, v].axis("off")
```

The pixel scale differs between runs by orders of magnitude, and no unit is given. Show each image on its own color scale and say so. Compare shapes, not brightness, unless both images are put on one stated scale.

## Functions

| call | returns |
|---|---|
| `info()` | dataset record, notes, citation, open questions, derived quantities |
| `citation()` | dataset citation and publications |
| `variables(role=None)` | the variable dictionary; role is 'input', 'output' or 'image' |
| `column(name)` | the stored column for any accepted name |
| `units(columns)` | paper name, unit, source, confirmed=False, open question per column |
| `count(where)` | number of runs matching |
| `runs(columns, where, order_by, descending, limit)` | example rows (each with `run_index`), `matched`, `units`; limit at most 5000 |
| `describe(columns, where)` | `n`, and per column in `stats`: mean, std, min, p05, p10, p25, p50, p75, p90, p95, max |
| `trend(x, y, bins, where, equal_count)` | per-bin x range and y percentiles |
| `correlations(target, candidates, where)` | r and r_with_abs per candidate |
| `nearest(targets, k, columns, where)` | closest runs and their distance; k at most 500 |
| `image_layout()` | image axes and channel names |
| `images(run_indexes)` | image arrays read from the publisher |

`where` is `{name: (lo, hi)}`, with `None` for an open side, or `{name: value}` for equality. `{"run_index": [...]}` selects runs by index; `order_by="run_index"` also works.

Errors are named:
- `UnknownName` for a variable or run that does not exist;
- `ValueError` for a limit, bin count or `k` out of range;
- `LakehouseError` for the service, including an expired FDP token. This dataset is public: it needs no token, but a token that is present and expired is refused until renewed with `%fdp_login`.
