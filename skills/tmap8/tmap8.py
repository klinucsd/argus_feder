"""Run TMAP8, INL's tritium transport code, installing it on first use.

fuel_cycle()  the tritium fuel cycle of a generic magnetic-fusion plant: startup
              inventory, holdup by processing block, doubling time.
run_input()   any other TMAP8 input file.
"""
import bisect
import csv
import json
import math
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import container_tool

TOOL = container_tool.Tool(
    name="tmap8", repo="idaholab/tmap8", tag="2026.05.10-0cdef71",
    digest="sha256:25eb50ad241b674fe20800393de9330d152b5c8df0a8259bbbf2e13c6fb9d2d6",
    exe="opt/tmap8/bin/tmap8-opt",
    keep=("opt/tmap8/bin", "opt/tmap8/lib", "opt/tmap8/share/moose",
          "opt/tmap8/share/solid_mechanics", "opt/tmap8/share/navier_stokes",
          "opt/tmap8/share/thermal_hydraulics", "opt/tmap8/share/stochastic_tools",
          "opt/tmap8/share/tmap8/tests/fuel_cycle_Abdou",
          "opt/petsc", "opt/libmesh", "opt/openmpi", "opt/vtk", "opt/wasp"),
    disk_gb=3)
CASE = "opt/tmap8/share/tmap8/tests/fuel_cycle_Abdou"

DAY = 86400.0
YEAR = 365 * DAY
DECAY = math.log(2) / 388800000.0          # the value in TMAP8's input file
KG_PER_S_PER_MW = 1e6 / (17.6e6 * 1.602176634e-19) * 3.0160492 * 1.66053907e-27

SYSTEMS = {
    "T_01_BZ": "breeding zone", "T_02_TES": "tritium extraction system",
    "T_03_FW": "first wall", "T_04_DIV": "divertor", "T_05_HX": "heat exchanger",
    "T_06_CPS": "coolant purification system", "T_07_vacuum": "vacuum pump",
    "T_08_FCU": "fuel clean-up", "T_09_ISS": "isotope separation system",
    "T_10_exhaust": "exhaust and water detritiation",
    "T_11_storage": "storage and management"}

_RES = ("breeding zone", "tritium extraction system", "first wall", "divertor",
        "heat exchanger", "coolant purification system", "vacuum pump",
        "fuel clean-up", "isotope separation system", "exhaust and water detritiation")
_LOSS = _RES + ("storage and management",)
_MEANING = {
    "TBR": ("-", "tritium breeding ratio"),
    "tritium_burn_rate": ("kg/s", "tritium burned in the plasma"),
    "tritium_burn_fraction": ("-", "fraction of the tritium entering the plasma that burns"),
    "tritium_fueling_efficiency": ("-", "fraction of the injected tritium that enters the plasma"),
    "TES_efficiency": ("-", "tritium extraction system efficiency"),
    "CPS_efficiency": ("-", "coolant purification system efficiency"),
    "BZ_HX_leak_fraction": ("-", "breeding zone to heat exchanger"),
    "P_FW_leak_fraction": ("-", "plasma to first wall"),
    "P_DIV_leak_fraction": ("-", "plasma to divertor"),
    "HX_FW_leak_fraction": ("-", "heat exchanger to first wall"),
    "HX_CPS_leak_fraction": ("-", "heat exchanger to coolant purification"),
    "HX_EXO_leak_fraction": ("-", "heat exchanger to exhaust processing"),
    "CPS_FW_leak_fraction": ("-", "coolant purification to first wall"),
    "ISS_EXO_leak_fraction": ("-", "isotope separation to exhaust processing"),
    "FCU_STO_fraction": ("-", "fuel clean-up straight to storage (direct internal recycling)"),
    **{f"residence{i}": ("s", f"residence time, {s}") for i, s in enumerate(_RES, 1)},
    **{f"epsilon{i}": ("-", f"non-radioactive loss fraction, {s}")
       for i, s in enumerate(_LOSS, 1)}}
_FRACTIONS = {k for k, (u, _) in _MEANING.items() if u == "-" and k != "TBR"}


class TMAP8Error(RuntimeError):
    """TMAP8 stopped with an error; the message carries TMAP8's own text."""


class NotSelfSufficient(ValueError):
    """The plant never recovers the tritium it burns, so no doubling time exists."""


def version():
    """The TMAP8 build used, for citing."""
    return {"code": "TMAP8", "developer": "Idaho National Laboratory",
            "image": f"{TOOL.repo}:{TOOL.tag}", "digest": TOOL.digest,
            "source": "https://github.com/idaholab/TMAP8", "license": "LGPL-2.1"}


def _workdir(out_dir):
    d = out_dir or os.path.join(os.environ.get("SAGE_OUTPUT_DIR", os.getcwd()), "tmap8_runs")
    os.makedirs(d, exist_ok=True)
    return os.path.abspath(d)


def run_input(path, overrides=(), timeout=1800):
    """Run a TMAP8 input file in its own directory. Installs TMAP8 if needed.

    `overrides` are TMAP8 command-line settings, "Block/param=value". Returns the
    log path. Raises TMAP8Error with TMAP8's message if the run fails.
    """
    exe = container_tool.ensure(TOOL)
    path = os.path.abspath(path)
    log = os.path.splitext(path)[0] + ".log"
    with open(log, "w", encoding="utf-8") as fh:
        try:
            rc = subprocess.run([exe, "-i", os.path.basename(path), *overrides],
                                cwd=os.path.dirname(path), stdout=fh,
                                stderr=subprocess.STDOUT, timeout=timeout, check=False,
                                env=container_tool.environment(TOOL)).returncode
        except subprocess.TimeoutExpired:
            raise TMAP8Error(f"TMAP8 did not finish within {timeout} s; log: {log}") from None
    if rc:
        with open(log, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        m = re.search(r"\*\*\* ERROR \*\*\*\s*(.+?)(?:\n\s*\n|Stack frames|$)", text, re.S)
        raise TMAP8Error((m.group(1).strip() if m else text[-600:]) + f" (log: {log})")
    return log


def parameters():
    """Every plant parameter: name, TMAP8's example value, unit, meaning."""
    container_tool.ensure(TOOL)
    with open(os.path.join(container_tool.home(TOOL), CASE, "fuel_cycle_abdou_base.i"),
              encoding="utf-8") as fh:
        text = fh.read()
    out = []
    for name, (unit, meaning) in _MEANING.items():
        m = re.search(r"^\s*\[%s\].*?^\s*value = ([-+.\deE]+)" % re.escape(name),
                      text, re.S | re.M)
        out.append({"name": name, "example_value": float(m.group(1)),
                    "unit": unit, "meaning": meaning})
    return out


def _simulate(run_dir, p, startup, years):
    """One TMAP8 run. Returns {column: [values]} with time in seconds."""
    os.makedirs(run_dir, exist_ok=True)
    src = os.path.join(container_tool.home(TOOL), CASE)
    for f in ("fuel_cycle.i", "fuel_cycle_abdou_base.i"):
        shutil.copy(os.path.join(src, f), run_dir)
    # TMAP8's example lets the time step grow past a year, which puts the storage
    # inventory off by tens of kg. Second-order steps of at most 90 days do not.
    ov = [f"Postprocessors/{k}/value={v!r}" for k, v in p.items()]
    ov += [f"Variables/T_11_storage/initial_condition={startup!r}",
           f"Executioner/end_time={years * YEAR!r}", "Executioner/scheme=bdf2",
           f"Executioner/dtmax={90 * DAY!r}", "Executioner/TimeStepper/growth_factor=1.2"]
    run_input(os.path.join(run_dir, "fuel_cycle.i"), ov)
    with open(os.path.join(run_dir, "fuel_cycle_out.csv"), encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    return {k: [float(r[k]) for r in rows] for k in rows[0]}


def _at(t, y, x):
    i = min(max(bisect.bisect_left(t, x), 1), len(t) - 1)
    return y[i - 1] + (y[i] - y[i - 1]) * (x - t[i - 1]) / (t[i] - t[i - 1])


def _crossing(t, y, level):
    """First time after the minimum of y at which y rises through `level`."""
    for i in range(y.index(min(y)) + 1, len(y)):
        if y[i - 1] < level <= y[i]:
            return t[i - 1] + (t[i] - t[i - 1]) * (level - y[i - 1]) / (y[i] - y[i - 1])
    return None


def _startup(t, base, reserve):
    """Startup inventory that keeps storage at or above `reserve`; None if the
    need is still growing at the end, i.e. the plant is not self-sufficient."""
    need = [(reserve - b) * math.exp(DECAY * x) for x, b in zip(t, base)]
    i = need.index(max(need))
    return None if t[i] > 0.9 * t[-1] else max(need[i], reserve)


def fuel_cycle(changes=None, *, fusion_power_mw=None, target_doubling_years=None,
               reserve_days=1.0, reserve_fraction=0.25, years=30, label="plant",
               out_dir=None):
    """Startup inventory, holdup and doubling time of a generic magnetic-fusion plant.

    changes                plant parameters to set, by the names in parameters();
                           everything else keeps TMAP8's example value.
    fusion_power_mw        sets the burn rate from D-T fusion power.
    target_doubling_years  solve for the TBR that gives this doubling time.
    reserve_days, reserve_fraction
                           storage must never fall below this many days of fuelling
                           times this fraction (plant keeps running on the reserve
                           while that fraction of the processing is down).
    """
    if not re.fullmatch(r"\w[\w.-]*", label):
        raise ValueError("label may hold letters, digits, '.', '-' and '_', and must "
                         "start with a letter or digit")
    table = parameters()
    p = {r["name"]: r["example_value"] for r in table}
    changes = dict(changes or {})
    unknown = sorted(set(changes) - set(p))
    if unknown:
        raise ValueError(f"unknown parameter(s) {unknown}; see parameters()")
    if fusion_power_mw is not None:
        if "tritium_burn_rate" in changes:
            raise ValueError("give fusion_power_mw or tritium_burn_rate, not both")
        changes["tritium_burn_rate"] = fusion_power_mw * KG_PER_S_PER_MW
    if target_doubling_years is not None:
        if "TBR" in changes:
            raise ValueError("give TBR or target_doubling_years, not both")
        if not 0 < target_doubling_years < 0.9 * years:
            raise ValueError("target_doubling_years must lie well inside `years`")
    p.update({k: float(v) for k, v in changes.items()})
    for k, v in p.items():
        if not math.isfinite(v) or v < 0 or (k in _FRACTIONS and v > 1):
            raise ValueError(f"{k}={v} is out of range")
        if v == 0 and (k.startswith("residence") or k in (
                "tritium_burn_rate", "tritium_burn_fraction", "tritium_fueling_efficiency")):
            raise ValueError(f"{k} must be above zero")

    container_tool.ensure(TOOL)
    out = os.path.join(_workdir(out_dir), label)
    fuelling = p["tritium_burn_rate"] / p["tritium_burn_fraction"] / p["tritium_fueling_efficiency"]
    reserve = fuelling * reserve_days * DAY * reserve_fraction
    # The equations are linear in the startup inventory and in the TBR, so runs with
    # ample storage give the answer for any value of either; a last run confirms it.
    ample = (p["tritium_burn_rate"] * years * YEAR * 2
             + fuelling * 5 * (DAY + sum(p[f"residence{i}"] for i in range(7, 11))))

    def base(tbr, tag):
        r = _simulate(os.path.join(out, tag), {**p, "TBR": tbr}, ample, years)
        return r["time"], [s - ample * math.exp(-DECAY * x)
                           for x, s in zip(r["time"], r["T_11_storage"])]

    if target_doubling_years is None:
        t, b = base(p["TBR"], "scan")
        startup = _startup(t, b, reserve)
    else:
        with ThreadPoolExecutor(2) as ex:
            (t, b1), (t2, b2) = ex.map(base, (1.0, 2.0), ("scan_a", "scan_b"))
        b2 = [_at(t2, b2, x) for x in t]

        def trial(tbr):
            bb = [u + (tbr - 1.0) * (w - u) for u, w in zip(b1, b2)]
            s = _startup(t, bb, reserve)
            if s is None:
                return None, None
            return s, _crossing(t, [y + s * math.exp(-DECAY * x)
                                    for x, y in zip(t, bb)], 2 * s)

        def solve(aim):
            lo, hi = 0.5, 5.0
            for _ in range(50):
                mid = (lo + hi) / 2
                td = trial(mid)[1]
                lo, hi = (mid, hi) if td is None or td > aim else (lo, mid)
            if hi > 4.99:
                raise NotSelfSufficient(f"no TBR up to 5 doubles the storage inventory in "
                                        f"{target_doubling_years} years")
            return hi, trial(hi)[0]
        goal = aim = target_doubling_years * YEAR
        p["TBR"], startup = solve(aim)
    if startup is None:
        raise NotSelfSufficient(
            f"with TBR {p['TBR']:g} the storage inventory is still falling after {years} "
            f"years: the plant does not breed enough tritium to replace burn, decay and losses")

    for _ in range(4):
        run = _simulate(os.path.join(out, "final"), p, startup, years)
        t, storage = run["time"], run["T_11_storage"]
        td = _crossing(t, storage, 2 * startup)
        if target_doubling_years is None or td is None or abs(td - goal) < 1e-3 * goal:
            break
        # The scan's time steps differ from this run's; aim off by the difference.
        aim += goal - td
        p["TBR"], startup = solve(aim)
    second = _crossing(t, storage, startup + reserve)
    process = [k for k in SYSTEMS if k != "T_11_storage"]
    total = [sum(run[k][i] for k in process) for i in range(len(t))]
    ts = os.path.join(out, "inventories.csv")
    with open(ts, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["time_days"] + [f"{SYSTEMS[k]} (kg)" for k in SYSTEMS]
                   + ["in-process holdup (kg)"])
        for i, x in enumerate(t):
            w.writerow([x / DAY] + [run[k][i] for k in SYSTEMS] + [total[i]])
    res = {
        "startup_inventory_kg": startup,
        "reserve_inventory_kg": reserve,
        "lowest_storage_kg": min(storage),
        "lowest_storage_day": t[storage.index(min(storage))] / DAY,
        "holdup_total_kg": total[-1],
        "holdup_by_block_kg": {SYSTEMS[k]: run[k][-1] for k in process},
        "holdup_time_years": t[-1] / YEAR,
        "doubling_time_years": td and td / YEAR,
        "years_until_a_second_plant_can_start": second and second / YEAR,
        "TBR": p["TBR"], "TBR_solved_for": target_doubling_years is not None,
        "burn_rate_kg_per_day": p["tritium_burn_rate"] * DAY,
        "fusion_power_mw": p["tritium_burn_rate"] / KG_PER_S_PER_MW,
        "fuelling_rate_kg_per_day": fuelling * DAY,
        "definitions": {
            "startup_inventory_kg": "smallest initial storage that keeps storage at or above "
                                    "the reserve at all times",
            "holdup": "tritium inside the ten processing blocks (storage excluded) at the "
                      "end of the run",
            "doubling_time_years": "time at which storage reaches twice the startup inventory; "
                                   "None if not within the run",
            "years_until_a_second_plant_can_start": "time at which storage reaches the startup "
                                                    "inventory plus the reserve"},
        "changed": sorted(changes) + (["TBR"] if target_doubling_years is not None else []),
        "kept_at_example_value": sorted(set(p) - set(changes)
                                        - ({"TBR"} if target_doubling_years is not None else set())),
        "parameters": {r["name"]: {"value": p[r["name"]], "unit": r["unit"],
                                   "meaning": r["meaning"]} for r in table},
        "timeseries_csv": ts, "tmap8": version()}
    res["result_json"] = os.path.join(out, "result.json")
    with open(res["result_json"], "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1)
    return res


def citation():
    """What to cite with a fuel_cycle() result."""
    return {"model": "M. Abdou et al., Physics and technology considerations for the "
                     "deuterium-tritium fuel cycle and conditions for tritium fuel self "
                     "sufficiency, Nucl. Fusion 61 (2021), doi:10.1088/1741-4326/abbf35",
            "code": version()}
