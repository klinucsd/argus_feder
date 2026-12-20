"""BCTF helium flow-loop experiment (ORNL HFLE): pressure drop and heat transfer in a helium-cooled tube.

What it is
----------
Thermal-hydraulic tests on ORNL's Helium Flow Loop Experiment, delivered to
FEDER by the BCTF collaborative. Helium at about 4 MPa flows through a round
test section; unheated sequences measure pressure drop, heated sequences add
wall temperatures. For every test the delivery holds the raw sensor log (a
LabVIEW .lvm file, about 10 Hz, 40 channels) and the provider's processed
per-test averages (friction factor, Reynolds number, pressure losses, heat
transfer coefficient, Nusselt number). `info()` returns the dataset record and
counts; quote counts and the scope from it, never from memory.

How it is served
----------------
Schema `bctf`, tables `hfle_task2_*`. Processed values are stored exactly as
delivered, one row per value, with the column name as written in the file; two
views pivot them per test (`friction`, `heat_transfer` here). The raw logs are a
table, one row per sample. Every delivered file is listed with its sha256 and a
download URL; the LUNA fibre-optic exports (several GB) stay on OSDF.

Caveats that travel with the data
---------------------------------
FEDER's review of the delivery recorded findings and questions for the
provider, who has not answered them yet. `issues()` returns them. Nothing has
been corrected; a value with a known problem is served as delivered and its
issue says so. Most derived quantities are not defined in the delivery
(`variables()` says which are).

Every table reference is schema-qualified: the lakehouse resolves a bare name
against `d3d` first.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from d3d_lakehouse import LakehouseError  # noqa: E402,F401
from d3d_lakehouse import query as _query_api  # noqa: E402

DATASET = "hfle_task2"
S = "bctf."
DATASETS = S + "datasets"
SEQUENCES = S + "hfle_task2_sequences"
TESTS = S + "hfle_task2_tests"
RESULTS = S + "hfle_task2_results"
DAQ = S + "hfle_task2_daq"
VARIABLES = S + "hfle_task2_variables"
FILES = S + "hfle_task2_files"
ISSUES = S + "hfle_task2_issues"
LUNA = S + "hfle_task2_luna_profile"
FRICTION_VIEW = S + "hfle_task2_friction"
HEAT_VIEW = S + "hfle_task2_heat_transfer"

KEY_COLUMNS = ("sequence_id", "sequence_date", "heated", "repeat_no", "test", "test_no")
MAX_RAW_ROWS = 5000          # one test's raw log is at most a few thousand rows

# Physical constant used by FEDER's derived quantities, not taken from the data.
R_HELIUM = 2077.1            # J/(kg K), specific gas constant of helium-4
ASSUMPTION_DENSITY = (
    "Helium density is not delivered (the DataLog density column is wrong by 1e6, issue N-02). "
    "FEDER computes it as an ideal gas, rho = P / (R_He T), R_He = 2077.1 J/(kg K), from the "
    "processed P and T of the same test. The delivery does not say whether T is bulk, inlet or "
    "mixed-mean (question Q-03). Helium at these conditions is close to ideal, but this is FEDER's "
    "assumption, not a provider value.")
_CACHE = {}


class UnknownName(ValueError):
    """A column, channel, sequence or test that does not exist; the message lists what does."""


def _query(sql, params=()):
    return _query_api(sql, params)


def _rows(sql, params=()):
    return [dict(r) for r in _query(sql, params)]


# --------------------------------------------------------------- metadata --

def info():
    """The dataset record, the sequences, and counts of tests and issues."""
    rec = _rows("SELECT * FROM " + DATASETS + " WHERE dataset_id = ?", (DATASET,))
    if not rec:
        raise LakehouseError("the dataset record %r is not in %s" % (DATASET, DATASETS))
    out = rec[0]
    out["sequences"] = sequences()
    c = _rows("SELECT count(*) AS n_tests, count(processed_row) AS n_processed_tests, "
              "count(*) FILTER (WHERE is_zero_test) AS n_zero_tests FROM " + TESTS)[0]
    out.update(c)
    out["issues_by_severity"] = {r["severity"]: r["n"] for r in _rows(
        "SELECT severity, count(*) AS n FROM " + ISSUES + " GROUP BY severity")}
    out["issue_status"] = _rows("SELECT DISTINCT status FROM " + ISSUES)[0]["status"]
    f = _rows("SELECT role, count(*) AS n, sum(bytes) AS bytes, count(*) FILTER (WHERE loaded) AS loaded "
              "FROM " + FILES + " GROUP BY role ORDER BY role")
    out["files_by_role"] = f
    return out


def citation():
    """How to cite the data: the provider, the document and the catalogue record. No DOI exists."""
    r = info()
    return {"provider": r["provider"], "documentation": r["documentation_file"],
            "catalogue": r["catalogue_url"], "contact": r["contact"], "doi": None,
            "note": "The delivery carries no licence, version or DOI (issue C-05)."}


def sequences():
    """The test sequences: date, heated or not, heater voltage, repeat number, test section."""
    if "seq" not in _CACHE:
        _CACHE["seq"] = _rows("SELECT * FROM " + SEQUENCES + " ORDER BY sequence_id")
    return [dict(r) for r in _CACHE["seq"]]


def tests(sequence_ids=None, processed_only=False):
    """One row per acquisition: its raw file, row count, LUNA files, and the processed
    row that belongs to it (None for the zero test and start-up transients)."""
    sql = "SELECT * FROM " + TESTS
    cond, params = [], []
    if sequence_ids is not None:
        ids = _ids(sequence_ids)
        cond.append("sequence_id IN (%s)" % ",".join("?" * len(ids)))
        params += ids
    if processed_only:
        cond.append("processed_row IS NOT NULL")
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    return _rows(sql + " ORDER BY sequence_id, test", tuple(params))


def variables(source_file=None):
    """Every delivered column name per file and every raw channel: the view column it
    feeds, the unit when the delivered name carries one, the provider's definition
    if the document gives one, and a note with who wrote it."""
    if "vars" not in _CACHE:
        _CACHE["vars"] = _rows("SELECT * FROM " + VARIABLES + " ORDER BY source_file, column_as_delivered")
    rows = [dict(r) for r in _CACHE["vars"]]
    if source_file is None:
        return rows
    hit = [r for r in rows if r["source_file"] == source_file]
    if not hit:
        raise UnknownName("no file %r; files: %s" % (source_file, sorted({r["source_file"] for r in rows})))
    return hit


def issues(ids=None, severity=None, text=None):
    """FEDER's review findings: id, severity, scope, description, evidence, impact,
    the question put to the provider, who raised it and its status."""
    sql, cond, params = "SELECT * FROM " + ISSUES, [], []
    if ids:
        ids = [ids] if isinstance(ids, str) else list(ids)
        cond.append("issue_id IN (%s)" % ",".join("?" * len(ids)))
        params += ids
    if severity:
        cond.append("severity = ?")
        params.append(severity)
    if text:
        cond.append("(description ILIKE ? OR scope ILIKE ? OR impact ILIKE ?)")
        params += ["%" + text + "%"] * 3
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    return _rows(sql + " ORDER BY issue_id", tuple(params))


def files(sequence_ids=None, role=None, extension=None, name_like=None):
    """Delivered files: path, sequence, role (raw, processed, figure, datalog,
    documentation, raw_converted), size, sha256, osdf_url, origin_url (downloadable
    over HTTPS) and whether the content is loaded in the database."""
    sql, cond, params = "SELECT * FROM " + FILES, [], []
    if sequence_ids is not None:
        ids = _ids(sequence_ids)
        cond.append("sequence_id IN (%s)" % ",".join("?" * len(ids)))
        params += ids
    for col, val in (("role", role), ("extension", extension)):
        if val:
            cond.append(col + " = ?")
            params.append(val)
    if name_like:
        cond.append("path ILIKE ?")
        params.append("%" + name_like + "%")
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    return _rows(sql + " ORDER BY path", tuple(params))


# ------------------------------------------------------- processed results --

def _ids(x):
    ids = [x] if isinstance(x, int) else list(x)
    known = {s["sequence_id"] for s in sequences()}
    bad = [i for i in ids if i not in known]
    if bad:
        raise UnknownName("no sequence %s; sequences are %s" % (bad, sorted(known)))
    return ids


def _view_columns(view):
    key = "cols:" + view
    if key not in _CACHE:
        r = _rows("SELECT * FROM " + view + " LIMIT 1")
        _CACHE[key] = list(r[0].keys()) if r else []
    return _CACHE[key]


def _where(where, allowed):
    cond, params = [], []
    for k, v in (where or {}).items():
        if k not in allowed:
            raise UnknownName("cannot filter on %r; columns are %s" % (k, allowed))
        if isinstance(v, tuple):
            lo, hi = v
            if lo is not None:
                cond.append("%s >= ?" % k)
                params.append(lo)
            if hi is not None:
                cond.append("%s <= ?" % k)
                params.append(hi)
        elif isinstance(v, (list, set)):
            v = list(v)
            cond.append("%s IN (%s)" % (k, ",".join("?" * len(v))))
            params += v
        else:
            cond.append("%s = ?" % k)
            params.append(v)
    return (" WHERE " + " AND ".join(cond)) if cond else "", params


def _units(view_cols):
    by = {}
    for v in variables():
        if v.get("view_column") in view_cols and v["source_file"] != ".lvm":
            by.setdefault(v["view_column"], set()).add(
                (v["source_file"], v["column_as_delivered"], v.get("unit")))
    return {c: [{"file": f, "delivered_name": n, "unit": u} for f, n, u in sorted(s, key=str)]
            for c, s in by.items()}


def _select(view, columns, where, order_by):
    allowed = _view_columns(view)
    cols = list(columns) if columns else [c for c in allowed if c not in KEY_COLUMNS]
    bad = [c for c in cols if c not in allowed]
    if bad:
        raise UnknownName("no column %s in %s; columns are %s" % (bad, view, allowed))
    w, params = _where(where, allowed)
    order = order_by or "sequence_id, test_no"
    if order.split()[0] not in allowed and order != "sequence_id, test_no":
        raise UnknownName("cannot order by %r" % order)
    rows = _rows("SELECT %s FROM %s%s ORDER BY %s" % (
        ", ".join(list(KEY_COLUMNS) + [c for c in cols if c not in KEY_COLUMNS]), view, w, order), tuple(params))
    return rows, cols


def friction(columns=None, where=None, order_by=None):
    """Per processed test: friction factor f and f*, Reynolds number Re and Re*, their
    del_ columns, and the pressure-loss table (mass flow, P, T, measured and
    test-section pressure drop, tee/expansion/contraction losses, lengths and diameters).

    where: {column: (lo, hi)} or {column: value} or {column: [values]} on any view
    column, e.g. {"heated": False}, {"re": (5e4, None)}, {"sequence_id": [1, 2]}."""
    rows, cols = _select(FRICTION_VIEW, columns, where, order_by)
    return {"rows": rows, "n": len(rows), "units": _units(cols),
            "definitions": "Not defined in the delivery: Darcy or Fanning f, what f*/Re* change, "
                           "and whether del_ is a standard deviation or an uncertainty (question Q-03). "
                           "dp_ts_pa is the bias-corrected test-section pressure drop (provider's document)."}


def heat_transfer(columns=None, where=None, order_by=None):
    """Per processed test of the heated sequences: heat-transfer coefficient, Nusselt
    number and Re, heat input and loss, inlet/outlet and wall temperatures, geometry.

    Columns ending _tc come from wall thermocouples, _luna from the fibre-optic probe;
    _unlabelled come from one sequence whose file names neither (issue S-01).
    Also returns heat_flux_w_m2, derived by FEDER as q_in_w / (pi * d_inner_m * l_heated_m)."""
    rows, cols = _select(HEAT_VIEW, columns, where, order_by)
    for r in rows:
        try:
            a = math.pi * r["d_inner_m"] * r["l_heated_m"]
            r["heat_flux_w_m2"] = r["q_in_w"] / a
        except (KeyError, TypeError):
            r["heat_flux_w_m2"] = None
    return {"rows": rows, "n": len(rows), "units": _units(cols),
            "derived": {"heat_flux_w_m2": "FEDER: Q_in / (pi D_inner L_heated), heated inner-wall area, "
                                          "from the delivered Q_in, D_inner and L_heated; W/m2. The delivery "
                                          "does not state the reference area of its own htc (Q-03)."},
            "definitions": "htc and Nu definitions, the (Tb/Tw)^-0.45 correction and the LUNA wall-temperature "
                           "conversion are not documented in the delivery (Q-03, Q-21). q_elec_w is the "
                           "constant heater setting, not a per-test measurement (issue N-04). p_as_delivered "
                           "is labelled Pa but holds MPa-sized numbers."}


def pumping_power(where=None):
    """Per processed test, the hydraulic power to push the helium through the test
    section: W = m_dot * dP_TS / rho. FEDER's calculation from delivered mass flow,
    test-section pressure drop, P and T, with helium density from the ideal-gas law
    (stated in `assumption`). Returns rows plus the method and the assumption."""
    r = friction(["mdot_g_s", "p_mpa", "t_c", "dp_ts_pa", "dp_meas_pa", "re", "f"], where)
    out = []
    for x in r["rows"]:
        rho = x["p_mpa"] * 1e6 / (R_HELIUM * (x["t_c"] + 273.15))
        m = x["mdot_g_s"] / 1000.0
        q = m / rho
        out.append(dict(x, rho_ideal_kg_m3=rho, vol_flow_m3_s=q,
                        pumping_power_ts_w=q * x["dp_ts_pa"], pumping_power_meas_w=q * x["dp_meas_pa"]))
    return {"rows": out, "n": len(out),
            "method": "W = (m_dot / rho) * dP; pumping_power_ts_w uses dP_TS (test section, bias-corrected), "
                      "pumping_power_meas_w uses dP_meas (between the pressure taps). Per test section, not a "
                      "whole loop or blanket.",
            "assumption": ASSUMPTION_DENSITY}


# ------------------------------------------------------------- raw data --

def raw_channels():
    """The raw LabVIEW channels: delivered name, stored column and unit."""
    return [{"channel": v["column_as_delivered"], "column": v["view_column"], "unit": v.get("unit")}
            for v in variables(".lvm")]


def _raw_cols(channels):
    chans = raw_channels()
    by = {}
    for c in chans:
        by[c["channel"]] = c["column"]
        by[c["column"]] = c["column"]
    if channels is None:
        return [c["column"] for c in chans]
    out = []
    for c in channels:
        if c not in by:
            raise UnknownName("no raw channel %r; channels are %s" % (c, [x["channel"] for x in chans]))
        out.append(by[c])
    return out


def _test_row(sequence_id, test):
    _ids(sequence_id)
    t = [x for x in tests(sequence_id) if x["test"] == test]
    if not t:
        raise UnknownName("no test %r in sequence %d; tests are %s"
                          % (test, sequence_id, [x["test"] for x in tests(sequence_id)]))
    return t[0]


def raw(sequence_id, test, channels=None):
    """Every raw sample of one test (one .lvm file), for the channels asked
    (delivered name or column; default all). Time is relative seconds."""
    t = _test_row(sequence_id, test)
    cols = _raw_cols(channels)
    if "time_s" not in cols:
        cols = ["time_s"] + cols
    rows = _rows("SELECT row_no, %s FROM %s WHERE sequence_id = ? AND test = ? ORDER BY row_no LIMIT %d"
                 % (", ".join(cols), DAQ, MAX_RAW_ROWS), (sequence_id, test))
    return {"sequence_id": sequence_id, "test": test, "daq_file": t["daq_file"], "rows": rows, "n": len(rows)}


def _stats(x):
    x = sorted(v for v in x if v is not None)
    n = len(x)
    if not n:
        return None
    k = int(n * 0.10)
    core = x[k:n - k] or x
    mean = sum(x) / n
    return {"n": n, "mean": mean, "median": (x[(n - 1) // 2] + x[n // 2]) / 2.0,
            "trimmed_mean_10pct": sum(core) / len(core), "min": x[0], "max": x[-1],
            "std": math.sqrt(sum((v - mean) ** 2 for v in x) / (n - 1)) if n > 1 else 0.0}


def raw_vs_processed(sequence_id, test, channels=None):
    """One test, side by side: every processed value delivered for it (file, delivered
    column name, value) and summary statistics of its raw channels (mean, median,
    10% trimmed mean, std, min, max). Which raw channel corresponds to which processed
    column is not documented; only the mass-flow pairing was checked at load."""
    t = _test_row(sequence_id, test)
    processed = _rows("SELECT source_file, column_no, column_as_delivered, value FROM " + RESULTS +
                      " WHERE sequence_id = ? AND test = ? ORDER BY source_file, column_no", (sequence_id, test))
    r = raw(sequence_id, test, channels)
    chans = {c["column"]: c for c in raw_channels()}
    summary = []
    for col in [c for c in r["rows"][0].keys() if c not in ("row_no",)] if r["rows"] else []:
        s = _stats([x[col] for x in r["rows"]])
        summary.append(dict(channel=chans.get(col, {}).get("channel", col), column=col,
                            unit=chans.get(col, {}).get("unit"), **(s or {})))
    return {"sequence_id": sequence_id, "test": test, "daq_file": t["daq_file"],
            "processed_row": t["processed_row"], "processed": processed, "raw_summary": summary,
            "pairing_check": {"processed_mdot_g_s": t["mdot_processed_g_s"],
                              "raw_massflow_trimmed_mean_g_s": t["mdot_daq_trimmed_g_s"]},
            "note": "The provider's processed values come from in-house MATLAB scripts that were not delivered, "
                    "with bias corrections that are not given (Q-04). Raw mass flow has isolated one-sample "
                    "spikes in many files (issue N-05); compare against the trimmed mean."}


def luna_profile(sequence_id=None, test=None):
    """The contact-corrected LUNA wall temperature along the heated length, where it was
    delivered (one sequence): position as delivered and temperature in C."""
    sql, cond, params = "SELECT * FROM " + LUNA, [], []
    if sequence_id is not None:
        cond.append("sequence_id = ?")
        params.append(sequence_id)
    if test is not None:
        cond.append("test = ?")
        params.append(test)
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    rows = _rows(sql + " ORDER BY sequence_id, test, row_no", tuple(params))
    return {"rows": rows, "n": len(rows),
            "note": "The file labels position 'x (mm)' but the values run 0 to about 0.325, the heated length "
                    "in metres (FEDER observation, not yet answered by the provider). Stored unconverted."}
