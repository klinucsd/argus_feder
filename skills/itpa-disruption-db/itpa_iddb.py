"""ITPA Disruption Database (IDDB): disruptions from many tokamaks on one schema.

What it is
----------
One row per disruption -- values at the moment of disruption, not time series --
from the machines that submitted to the database. `index_info()` returns the
release, the machines and how many entries each has, and the citation to quote
with any result.

The variables come in three tables, which is how the database itself defines
them: general (the base variables), impurity injection (mitigation) and halo
current. `entries(table=...)` returns one of the three.

Two reference times are columns: `timed` (t_D, the disruption time) and
`timedidtmax` (the time of maximum current-quench rate). `entries(ref=...)`
filters on either.

Where the values come from
--------------------------
The release is not the whole database: the per-machine submission files hold
values it lacks, and records it dropped. Those are served too. Every row says
which of its values came from a submission file (`filled_from_submissions`),
whether it is in the release (`in_release`), and what is known to be wrong
with it (`quality_flags`).

Two traps
---------
* Units. Some machines' values for some variables break the documented unit.
  They are served as released and NOT converted. `unit_caveats()` lists them,
  read from the database; asking `entries()` for such a column on such a
  machine raises UnitInconsistent unless the caller accepts the caveat. A
  cross-machine fit on them is silently wrong.
* Population. These are the disruptions each machine chose to submit, not a
  sample of each machine. A rate or fraction over them describes the
  submissions. Rows without a reference time drop out of any filter on it --
  say so when quoting a count.

Every table reference is schema-qualified: the lakehouse resolves a bare name
against `d3d` first.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from d3d_lakehouse import LakehouseError  # noqa: E402,F401
from d3d_lakehouse import query as _query_api  # noqa: E402

TABLES = {"general": "disruption.iddb_general",
          "injection": "disruption.iddb_injection",
          "halo": "disruption.iddb_halo"}
GROUP_OF_TABLE = {"general": "base", "injection": "injection", "halo": "halo"}
REFERENCE_TIMES = ("timed", "timedidtmax")

# The database's own machine codes, and the names people use for them.
MACHINES = {
    "cmod": ("cmod", "c-mod", "alcator c-mod", "alcator"),
    "d3d": ("d3d", "diii-d", "diiid", "d-iii-d"),
    "jet": ("jet",),
    "nstx": ("nstx",),
    "mast": ("mast",),
    "augd": ("augd", "aug", "asdex upgrade", "asdex-upgrade", "asdex"),
    "jt60": ("jt60", "jt-60", "jt-60u", "jt60u"),
    "aditya": ("aditya",),
    "tcv": ("tcv",),
    "t10": ("t10", "t-10"),
}
_ALIAS = {a: code for code, names in MACHINES.items() for a in names}


# Always returned, whatever columns are asked for: what a row is, and what
# is known about where its values came from.
_KEY_COLUMNS = ("machine", "shot", "in_release")
_TRAILER = ("filled_from_submissions", "quality_flags")


class UnitInconsistent(ValueError):
    """A requested column breaks its documented unit on a requested machine.

    Raised rather than warned: the values are real and plausible-looking, which
    is exactly what makes a cross-machine comparison on them silently wrong.
    """


class UnknownName(LookupError):
    """A machine, table, reference time or variable this database does not have."""


def _query(sql, params=()):
    return _query_api(sql, params)


_CACHE = {}


def _machines_present():
    if "machines" not in _CACHE:
        rows = _query("SELECT DISTINCT machine FROM disruption.iddb_entries ORDER BY machine")
        _CACHE["machines"] = [r["machine"] for r in rows]
    return _CACHE["machines"]


def machine_code(name):
    """'DIII-D' -> 'd3d'. The database's own codes are what its rows carry.

    Common names are translated; any code the database itself carries is
    accepted as is, so a machine added in a later release needs no change here.
    """
    key = str(name).strip().lower()
    code = _ALIAS.get(key, key)
    present = _machines_present()
    if code not in present:
        raise UnknownName(f"no machine {name!r} in the IDDB. It holds: {', '.join(present)}")
    return code


def citation():
    """The reference to quote with any IDDB result, as stored with the data."""
    if "citation" not in _CACHE:
        rows = _query("SELECT obj_description('disruption.iddb_entries'::regclass, 'pg_class') AS c")
        text = (rows[0]["c"] or "") if rows else ""
        _CACHE["citation"] = text.split("Cite:", 1)[1].strip() if "Cite:" in text else text
    return _CACHE["citation"]


def unit_caveats():
    """(machine, variable) pairs whose values break the documented unit, read
    from the database's quality flags, with the note explaining each."""
    if "units" not in _CACHE:
        rows = _query("SELECT machine, variable, MAX(detail) AS note, COUNT(*) AS n_rows"
                      " FROM disruption.iddb_quality WHERE issue = 'unit_inconsistent'"
                      " GROUP BY machine, variable ORDER BY machine, variable")
        _CACHE["units"] = {(r["machine"], r["variable"]): r["note"] for r in rows}
    return dict(_CACHE["units"])


def _machines(machines):
    if machines is None:
        return None
    if isinstance(machines, str):
        machines = [machines]
    return sorted({machine_code(m) for m in machines})


# --------------------------------------------------------------------------
# what this database is
# --------------------------------------------------------------------------

def index_info():
    """What the database holds, where it came from, and how to cite it.

    Call this before quoting a count: the counts are of submitted disruptions,
    per machine, not of each machine's disruptions.
    """
    run = _query("SELECT * FROM disruption.ingest_runs"
                 " WHERE package = 'ITPA Disruption Database' ORDER BY run_id DESC LIMIT 1")
    per_machine = _query(
        "SELECT machine, COUNT(*) AS n_entries,"
        " COUNT(*) FILTER (WHERE in_release) AS n_in_release,"
        " COUNT(timed) AS n_with_timed, MIN(shot) AS shot_min, MAX(shot) AS shot_max"
        " FROM disruption.iddb_general GROUP BY machine ORDER BY COUNT(*) DESC")
    info = dict(run[0]) if run else {}
    info.update(
        citation=citation(),
        tables={t: v for t, v in TABLES.items()},
        reference_times=REFERENCE_TIMES,
        machines=[dict(r) for r in per_machine],
        is_representative_sample=False,
        coverage_note=(
            "One row per disruption each machine submitted, not every disruption "
            "of that machine. Rows without timed drop out of any filter on t_D."),
        unit_caveats=[dict(machine=m, variable=v, note=n)
                      for (m, v), n in unit_caveats().items()],
    )
    return info


def variables(table=None):
    """Every variable with its table, unit, type, description and required flag.

    `table` is 'general', 'injection' or 'halo'; None returns all, including the
    columns the variable document does not define (documented = false).
    """
    if table is None:
        return _query("SELECT * FROM disruption.iddb_variables ORDER BY release_position NULLS LAST, name")
    if table not in TABLES:
        raise UnknownName(f"table must be one of {sorted(TABLES)}, not {table!r}")
    return _query("SELECT * FROM disruption.iddb_variables WHERE group_name = ?"
                  " ORDER BY release_position", (GROUP_OF_TABLE[table],))


def variable_info(name):
    rows = _query("SELECT * FROM disruption.iddb_variables WHERE name = ?", (name.lower(),))
    if not rows:
        raise UnknownName(f"no variable {name!r}; call variables() for the list")
    return rows[0]


# --------------------------------------------------------------------------
# entries -- the question's three tables
# --------------------------------------------------------------------------

def _view_columns(table):
    """The columns of one view, in order, from the database itself."""
    rows = _query("SELECT column_name FROM information_schema.columns"
                  " WHERE table_schema = 'disruption' AND table_name = ?"
                  " ORDER BY ordinal_position", (TABLES[table].split(".")[1],))
    return [r["column_name"] for r in rows]


def entries(machines=None, shots=None, table="general", ref=None,
            t_min=None, t_max=None, columns=None, accept_unit_caveats=False,
            limit=None):
    """IDDB entries from one of its three tables, for groups of machines and shots.

    machines   one name or a list ('DIII-D', 'jet', 'C-Mod' ...); None = all
    shots      a list of shot numbers; None = all. Shot numbers are per machine,
               so pass machines too when they could collide.
    table      'general' | 'injection' | 'halo'
    ref        'timed' (t_D) | 'timedidtmax' (t at max dI/dt): the reference time
               t_min / t_max apply to. A window may be one pair for all machines
               or a dict {machine: (t_min, t_max)}. Machine clocks differ, so
               one window for several machines is rarely what is meant: look at
               each machine's range first (min/max of the reference time).
    columns    variable names to return; None = every column of the table.
               machine, shot, in_release, filled_from_submissions and
               quality_flags are always included.
    accept_unit_caveats  set True only after accounting for the units listed
               by unit_caveats(); otherwise asking for those columns on those
               machines raises UnitInconsistent.

    Returns a list of rows. Quote citation() with any result.
    """
    if table not in TABLES:
        raise UnknownName(f"table must be one of {sorted(TABLES)}, not {table!r}")
    codes = _machines(machines)
    available = _view_columns(table)

    if columns is None:
        cols = [c for c in available]
    else:
        if isinstance(columns, str):
            columns = [columns]
        wanted = [c.lower() for c in columns]
        unknown = [c for c in wanted if c not in available]
        if unknown:
            raise UnknownName(
                f"{unknown} not in the {table} table. Its variables: "
                + ", ".join(c for c in available if c not in _KEY_COLUMNS + _TRAILER)
                + ". Another table may hold them: call variable_info(name).")
        cols = list(_KEY_COLUMNS) + [c for c in wanted if c not in _KEY_COLUMNS + _TRAILER] + list(_TRAILER)

    if columns is not None and not accept_unit_caveats:
        caveats = unit_caveats()
        hit = [(m, v) for (m, v) in caveats
               if v in cols and (codes is None or m in codes)]
        if hit:
            raise UnitInconsistent(
                "; ".join(f"{v} on {m}: {caveats[(m, v)]}" for m, v in hit)
                + ". Served as released, not converted. Exclude that machine, or pass "
                  "accept_unit_caveats=True once the unit is accounted for.")

    where, params = [], []
    if codes is not None:
        where.append("machine IN (?)")
        params.append(codes)
    if shots is not None:
        shots = [int(s) for s in ([shots] if isinstance(shots, (int, str)) else shots)]
        if not shots:
            return []
        where.append("shot IN (?)")
        params.append(shots)

    if (t_min is not None or t_max is not None) and ref is None:
        raise ValueError("t_min/t_max need ref='timed' or ref='timedidtmax'")
    if ref is not None:
        if ref not in REFERENCE_TIMES:
            raise UnknownName(f"ref must be one of {REFERENCE_TIMES}, not {ref!r}")
        if ref not in available:
            raise UnknownName(f"{ref} is not a column of the {table} table")
        if isinstance(t_min, dict):
            windows = {machine_code(m): w for m, w in t_min.items()}
            clauses = []
            for m, (lo, hi) in windows.items():
                clauses.append(f"(machine = ? AND {ref} BETWEEN ? AND ?)")
                params.extend([m, float(lo), float(hi)])
            where.append("(" + " OR ".join(clauses) + ")")
        else:
            where.append(f"{ref} IS NOT NULL")
            if t_min is not None:
                where.append(f"{ref} >= ?")
                params.append(float(t_min))
            if t_max is not None:
                where.append(f"{ref} <= ?")
                params.append(float(t_max))

    sql = ("SELECT " + ", ".join(f'"{c}"' for c in cols) + " FROM " + TABLES[table]
           + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY machine, shot")
    if limit is not None:
        sql += " LIMIT %d" % int(limit)
    return _query(sql, tuple(params))


# --------------------------------------------------------------------------
# what is known about the values
# --------------------------------------------------------------------------

def quality(machines=None, shots=None, issue=None):
    """Known issues per row: realigned rows, values lost in the release's export,
    unit inconsistencies, unreadable submission values, submissions that disagree."""
    where, params = [], []
    codes = _machines(machines)
    if codes is not None:
        where.append("machine IN (?)")
        params.append(codes)
    if shots is not None:
        where.append("shot IN (?)")
        params.append([int(s) for s in shots])
    if issue is not None:
        where.append("issue = ?")
        params.append(issue)
    return _query("SELECT machine, shot, variable, issue, detail FROM disruption.iddb_quality"
                  + (" WHERE " + " AND ".join(where) if where else "")
                  + " ORDER BY machine, shot, issue", tuple(params))


def conflicts(machines=None, shots=None):
    """Values where a submission file disagrees with the release. The release
    value is the one served; this is the other."""
    where, params = [], []
    codes = _machines(machines)
    if codes is not None:
        where.append("machine IN (?)")
        params.append(codes)
    if shots is not None:
        where.append("shot IN (?)")
        params.append([int(s) for s in shots])
    return _query("SELECT * FROM disruption.iddb_conflicts"
                  + (" WHERE " + " AND ".join(where) if where else "")
                  + " ORDER BY machine, shot, variable", tuple(params))
