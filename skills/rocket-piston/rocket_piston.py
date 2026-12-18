"""Rocket-Piston ensemble: 3D simulations of inertial confinement fusion implosions.

What it is
----------
An ensemble of simulations from the multi-rocket piston (RP) model of NIF
implosions. Each run has scalar inputs (drive and capsule parameters and
spherical-harmonic asymmetry modes), scalar outputs (yield, ion temperature,
bang time, burn width, down-scatter ratio, hot-spot velocity, areal density,
residual kinetic energy) and neutron images from three views in two energy
channels. `info()` returns the dataset record, its citation, its notes and the
questions still open with the provider; quote counts from it, never from memory.

How it is served
----------------
Inputs and output scalars are a table, one row per run, keyed by `run_index`
(the run's row in the released arrays). Images are not in the database: the
files table records where each run's images sit in the published files, and
`images()` reads just those bytes from the publisher.

Units
-----
The provider's files carry no units. The units served are the ones printed in
the paper, with that source, and some disagree with the stored values. Every
function that returns values also returns `units` for the columns involved:
paper name, paper unit, source and any open question. Quote the unit with its
status; never convert a value whose unit has an open question.

Every table reference is schema-qualified: the lakehouse resolves a bare name
against `d3d` first.
"""
import os
import re
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from d3d_lakehouse import LakehouseError  # noqa: E402,F401
from d3d_lakehouse import query as _query_api  # noqa: E402

DATASET = "rocket_piston"
RUNS = "icf.rocket_piston_runs"
VARIABLES = "icf.rocket_piston_variables"
FILES = "icf.rocket_piston_files"
DATASETS = "icf.datasets"
RUN_INDEX = "run_index"      # the run's identity; usable in where and order_by

# Quantities computed from stored columns. Each names its inputs, so its unit
# status is inherited from them.
DERIVED = {
    "velocity_magnitude": ("sqrt(power(velocity_x, 2) + power(velocity_y, 2) + power(velocity_z, 2))",
                           ("velocity_x", "velocity_y", "velocity_z"),
                           "magnitude of the hot-spot velocity vector"),
}

MAX_IMAGE_RUNS = 50          # images are fetched one HTTP range per run
_UA = {"User-Agent": "feder-rocket-piston-skill/1.0"}
_CACHE = {}


class UnknownName(ValueError):
    """A variable name that matches nothing in the dataset; the message lists close names."""


def _query(sql, params=()):
    return _query_api(sql, params)


# --------------------------------------------------------------- metadata --

def info():
    """The dataset record: title, version, DOI, license, run count, notes, citation,
    plus every variable that carries an open question."""
    rows = _query("SELECT * FROM " + DATASETS + " WHERE dataset_id = ?", (DATASET,))
    if not rows:
        raise LakehouseError("the dataset record %r is not in %s" % (DATASET, DATASETS))
    out = dict(rows[0])
    out["open_questions"] = [
        {"column": v["column_name"], "source_name": v["source_name"], "question": v["open_question"],
         "raised_by": v.get("open_question_raised_by")}
        for v in variables() if v.get("open_question")]
    out["derived_quantities"] = {k: d[2] for k, d in DERIVED.items()}
    return out


def citation():
    """The dataset citation and its associated publications."""
    r = info()
    return {"dataset": r["citation"], "publications": r.get("publications")}


def variables(role=None):
    """Every input, output and image channel: provider name, paper name and unit,
    source, how the names were matched, open question, and n_distinct/min/median/max."""
    if "vars" not in _CACHE:
        _CACHE["vars"] = [dict(r) for r in _query(
            "SELECT * FROM " + VARIABLES + " ORDER BY role, position")]
    rows = _CACHE["vars"]
    if role is None:
        return list(rows)
    if role not in ("input", "output", "image"):
        raise UnknownName("role must be 'input', 'output' or 'image', not %r" % (role,))
    return [r for r in rows if r["role"] == role]


def _norm(s):
    return re.sub(r"[^0-9a-z]+", "", str(s).lower().replace("ρ", "rho"))


def column(name):
    """The stored column for a name given as the column, the provider's name or the
    paper's name (case and punctuation ignored), or a derived quantity."""
    if name in DERIVED:
        return name
    want = _norm(name)
    hits = []
    for v in variables():
        if v["role"] == "image":
            continue
        if want in (_norm(v["column_name"]), _norm(v["source_name"])):
            return v["column_name"]
        if v["paper_name"] and want == _norm(v["paper_name"]):
            hits.append(v["column_name"])
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise UnknownName("%r is the paper's name for several columns: %s" % (name, hits))
    close = [v["column_name"] for v in variables()
             if v["role"] != "image" and (want in _norm(v["column_name"]) or want in _norm(v["source_name"])
                                          or (v["paper_name"] and want in _norm(v["paper_name"])))]
    raise UnknownName("no variable %r. Close: %s. variables() lists all; derived: %s"
                      % (name, close or "none", sorted(DERIVED)))


def _expr(col):
    return DERIVED[col][0] if col in DERIVED else col


def units(columns):
    """For each column: paper name, paper unit, its source, and any open question.
    confirmed is False for every unit: the provider's files carry none."""
    out = {}
    by = {v["column_name"]: v for v in variables()}
    for c in columns:
        c = column(c)
        parts = DERIVED[c][1] if c in DERIVED else (c,)
        qs = [by[p]["open_question"] for p in parts if by[p].get("open_question")]
        rb = sorted({by[p].get("open_question_raised_by") for p in parts
                     if by[p].get("open_question") and by[p].get("open_question_raised_by")})
        v = by[parts[0]]
        out[c] = {"paper_name": DERIVED[c][2] if c in DERIVED else v["paper_name"],
                  "paper_unit": v["paper_unit"],
                  "source": v["paper_source"],
                  "confirmed": False,
                  "open_question": "; ".join(qs) or None,
                  "open_question_raised_by": "; ".join(rb) or None}
    return out


def _where(where):
    """{column: (lo, hi)} -> SQL and params. None on either side leaves it open;
    a single number means equality. run_index also takes a list of run indexes."""
    if not where:
        return "", []
    sql, params = [], []
    for name, rng in where.items():
        if name == RUN_INDEX and isinstance(rng, (list, set, frozenset)):
            ids = [int(i) for i in rng]
            if not ids:
                raise ValueError("an empty run_index list matches nothing")
            sql.append("run_index IN (%s)" % ", ".join("?" * len(ids)))
            params.extend(ids)
            continue
        e = RUN_INDEX if name == RUN_INDEX else _expr(column(name))
        if isinstance(rng, (int, float)):
            sql.append("%s = ?" % e)
            params.append(float(rng))
            continue
        lo, hi = rng
        if lo is not None:
            sql.append("%s >= ?" % e)
            params.append(float(lo))
        if hi is not None:
            sql.append("%s <= ?" % e)
            params.append(float(hi))
    return (" WHERE " + " AND ".join(sql)) if sql else "", params


# ------------------------------------------------------------------- data --

def count(where=None):
    """How many runs satisfy `where`."""
    w, p = _where(where)
    return _query("SELECT count(*) AS n FROM " + RUNS + w, tuple(p))[0]["n"]


def runs(columns=None, where=None, order_by=None, descending=True, limit=100):
    """Rows of the run table.

    columns    names to return (any form `column()` accepts); None = all inputs and outputs
    where      {name: (lo, hi)}; None on a side leaves it open; {"run_index": [i, j, ...]}
               selects runs by index
    order_by   a name; descending=True puts the largest first
    limit      at most 5000; aggregate with describe/trend/correlations instead of pulling rows
    """
    limit = int(limit)
    if not 0 < limit <= 5000:
        raise ValueError("limit must be 1..5000; aggregate in SQL with describe(), trend() or correlations()")
    cols = [column(c) for c in columns if c != RUN_INDEX] if columns else \
        [v["column_name"] for v in variables() if v["role"] in ("input", "output")]
    sel = ", ".join("%s AS %s" % (_expr(c), c) for c in cols)
    w, p = _where(where)
    sql = "SELECT run_index, image_chunk, image_row, %s FROM %s%s" % (sel, RUNS, w)
    if order_by:
        key = RUN_INDEX if order_by == RUN_INDEX else _expr(column(order_by))
        sql += " ORDER BY %s %s, run_index" % (key, "DESC" if descending else "ASC")
    else:
        sql += " ORDER BY run_index"
    sql += " LIMIT %d" % limit
    return {"runs": [dict(r) for r in _query(sql, tuple(p))],
            "units": units(cols), "matched": count(where)}


def describe(columns=None, where=None):
    """Distribution of each column over the runs in `where`: n, mean, std, min,
    5/10/25/50/75/90/95th percentiles, max. None = every output."""
    cols = [column(c) for c in columns] if columns else [v["column_name"] for v in variables("output")]
    w, p = _where(where)
    stats = []
    for c in cols:
        e = _expr(c)
        stats.append(
            "avg(%s) AS %s__mean, stddev_pop(%s) AS %s__std, min(%s) AS %s__min, max(%s) AS %s__max, "
            "percentile_cont(0.05) WITHIN GROUP (ORDER BY %s) AS %s__p05, "
            "percentile_cont(0.10) WITHIN GROUP (ORDER BY %s) AS %s__p10, "
            "percentile_cont(0.25) WITHIN GROUP (ORDER BY %s) AS %s__p25, "
            "percentile_cont(0.5) WITHIN GROUP (ORDER BY %s) AS %s__p50, "
            "percentile_cont(0.75) WITHIN GROUP (ORDER BY %s) AS %s__p75, "
            "percentile_cont(0.90) WITHIN GROUP (ORDER BY %s) AS %s__p90, "
            "percentile_cont(0.95) WITHIN GROUP (ORDER BY %s) AS %s__p95"
            % tuple(x for _ in range(11) for x in (e, c)))
    r = _query("SELECT count(*) AS n, %s FROM %s%s" % (", ".join(stats), RUNS, w), tuple(p))[0]
    out = {c: {k: r["%s__%s" % (c, k)] for k in ("mean", "std", "min", "p05", "p10", "p25", "p50", "p75", "p90", "p95", "max")}
           for c in cols}
    return {"n": r["n"], "stats": out, "units": units(cols)}


def trend(x, y, bins=10, where=None, equal_count=True):
    """How y changes across x: x split into `bins` bins (equal-count by default,
    equal-width with equal_count=False); per bin the x range, n, and y's
    10th/50th/90th percentiles and mean."""
    xc, yc = column(x), column(y)
    xe, ye = _expr(xc), _expr(yc)
    bins = int(bins)
    if not 2 <= bins <= 100:
        raise ValueError("bins must be 2..100")
    w, p = _where(where)
    if equal_count:
        b = "ntile(%d) OVER (ORDER BY %s)" % (bins, xe)
        inner = "SELECT %s AS x, %s AS y, %s AS bin FROM %s%s" % (xe, ye, b, RUNS, w)
    else:
        inner = ("SELECT x, y, least(width_bucket(x, lo, hi, %d), %d) AS bin FROM "
                 "(SELECT %s AS x, %s AS y, min(%s) OVER () AS lo, max(%s) OVER () AS hi FROM %s%s) s"
                 % (bins, bins, xe, ye, xe, xe, RUNS, w))
    sql = ("SELECT bin, count(*) AS n, min(x) AS x_min, max(x) AS x_max, "
           "percentile_cont(0.5) WITHIN GROUP (ORDER BY x) AS x_median, avg(y) AS y_mean, "
           "percentile_cont(0.1) WITHIN GROUP (ORDER BY y) AS y_p10, "
           "percentile_cont(0.5) WITHIN GROUP (ORDER BY y) AS y_p50, "
           "percentile_cont(0.9) WITHIN GROUP (ORDER BY y) AS y_p90 "
           "FROM (%s) t GROUP BY bin ORDER BY bin" % inner)
    return {"x": xc, "y": yc, "bins": [dict(r) for r in _query(sql, tuple(p))], "units": units([xc, yc])}


def correlations(target, candidates=None, where=None):
    """Pearson correlation of `target` with each candidate, and with the candidate's
    absolute value (for signed inputs such as asymmetry modes, where size matters
    rather than sign), over the runs in `where`. Sorted by the larger |r|.
    None = every input."""
    t = column(target)
    cands = [column(c) for c in candidates] if candidates else [v["column_name"] for v in variables("input")]
    cands = [c for c in cands if c != t]
    w, p = _where(where)
    te = _expr(t)
    parts = []
    for c in cands:
        e = _expr(c)
        parts.append("corr(%s, %s) AS %s__r, corr(%s, abs(%s)) AS %s__rabs" % (te, e, c, te, e, c))
    r = _query("SELECT count(*) AS n, %s FROM %s%s" % (", ".join(parts), RUNS, w), tuple(p))[0]
    rows = [{"column": c, "r": r["%s__r" % c], "r_with_abs": r["%s__rabs" % c]} for c in cands]
    rows.sort(key=lambda d: -max(abs(d["r"] or 0), abs(d["r_with_abs"] or 0)))
    return {"target": t, "n": r["n"], "correlations": rows, "units": units([t] + cands),
            "note": "correlation over this ensemble's sampling of inputs, not a causal effect"}


def nearest(targets, k=10, columns=None, where=None):
    """Runs whose values are closest to `targets` ({name: value}), distance measured
    in units of each target column's standard deviation over the ensemble.
    Returns the runs with their distance, the targeted values and `columns`
    (None = all inputs)."""
    if not targets:
        raise ValueError("targets must name at least one column and value")
    k = int(k)
    if not 1 <= k <= 500:
        raise ValueError("k must be 1..500")
    tcols = {column(n): float(v) for n, v in targets.items()}
    show = [column(c) for c in columns] if columns else [v["column_name"] for v in variables("input")]
    w, p = _where(where)
    sd = ", ".join("stddev_pop(%s) AS %s__sd" % (_expr(c), c) for c in tcols)
    dist = " + ".join("power((%s - ?) / s.%s__sd, 2)" % (_expr(c), c) for c in tcols)
    sel = ", ".join("%s AS %s" % (_expr(c), c) for c in dict.fromkeys(list(tcols) + show))
    sql = ("WITH s AS (SELECT %s FROM %s) SELECT r.run_index, sqrt(%s) AS distance, %s "
           "FROM %s r CROSS JOIN s%s ORDER BY distance, r.run_index LIMIT %d"
           % (sd, RUNS, dist, sel, RUNS, w, k))
    params = tuple(list(tcols.values()) + p)
    return {"targets": tcols, "runs": [dict(r) for r in _query(sql, params)],
            "units": units(list(dict.fromkeys(list(tcols) + show))),
            "distance": "sqrt(sum(((value - target) / ensemble std)^2)) over the target columns"}


# ----------------------------------------------------------------- images --

def image_layout():
    """What the image axes are: (view, channel, y, x), with each channel's name,
    the paper's name, and any open question."""
    ch = variables("image")
    return {"axes": ("view", "channel", "y", "x"),
            "channels": [{"index": v["position"], "paper_name": v["paper_name"],
                          "name_match": v["name_match"], "open_question": v["open_question"]} for v in ch]}


def images(run_indexes):
    """The neutron images of the given runs, read from the publisher by byte range.

    Returns {run_index: array of shape (view, channel, y, x)} as numpy float32 when
    numpy is available, else nested lists. At most MAX_IMAGE_RUNS runs per call.
    """
    idx = sorted({int(i) for i in run_indexes})
    if not idx:
        return {}
    if len(idx) > MAX_IMAGE_RUNS:
        raise ValueError("at most %d runs per call; choose the runs with runs() or nearest() first"
                         % MAX_IMAGE_RUNS)
    rows = _query(
        "SELECT r.run_index, f.access_url, f.header_bytes, f.bytes_per_run, f.first_run_index, f.shape, f.dtype "
        "FROM " + RUNS + " r JOIN " + FILES + " f ON f.role = 'images' "
        "AND r.run_index BETWEEN f.first_run_index AND f.first_run_index + f.n_rows - 1 "
        "WHERE r.run_index IN (?)", (idx,))
    found = {r["run_index"] for r in rows}
    missing = [i for i in idx if i not in found]
    if missing:
        raise UnknownName("no such run_index: %s" % missing[:10])
    try:
        import numpy as np
    except ImportError:
        np = None
    out = {}
    for r in rows:
        start = int(r["header_bytes"]) + (int(r["run_index"]) - int(r["first_run_index"])) * int(r["bytes_per_run"])
        n = int(r["bytes_per_run"])
        req = urllib.request.Request(r["access_url"], headers=dict(_UA, Range="bytes=%d-%d" % (start, start + n - 1)))
        with urllib.request.urlopen(req, timeout=120) as resp:
            b = resp.read()
        if len(b) != n:
            raise LakehouseError("run %s: got %d image bytes, expected %d" % (r["run_index"], len(b), n))
        shape = tuple(int(s) for s in re.findall(r"\d+", r["shape"]))[1:]
        if np is not None:
            out[r["run_index"]] = np.frombuffer(b, dtype=r["dtype"]).reshape(shape)
        else:
            import struct
            vals = struct.unpack("<%df" % (n // 4), b)
            out[r["run_index"]] = _nest(list(vals), shape)
    return out


def _nest(flat, shape):
    if len(shape) == 1:
        return flat
    step = len(flat) // shape[0]
    return [_nest(flat[i * step:(i + 1) * step], shape[1:]) for i in range(shape[0])]
