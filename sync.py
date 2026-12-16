#!/usr/bin/env python3
"""
Garmin Connect -> local fitness repo sync.

Reads credentials from a local .env (never committed), logs into Garmin,
and appends recent activities + body/wellness metrics into this repo:
  - metrics.csv           (per day: weight, VO2max, resting HR, HRV, sleep,
                           stress, Body Battery, respiration, SpO2, steps,
                           intensity minutes, training status)
  - logs/YYYY-MM.md       (activity/ride/workout entries, newest at top)

Auth tokens are cached under ~/.garminconnect so MFA is only asked once.

Usage:
    python3 sync.py                # sync the last 7 days
    python3 sync.py --days 30      # sync the last 30 days
    python3 sync.py --start 2026-01-01 --end 2026-01-31
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent
METRICS_CSV = REPO / "metrics.csv"
LOGS_DIR = REPO / "logs"
TOKENSTORE = os.path.expanduser(os.environ.get("GARMINTOKENS", "~/.garminconnect"))

METRICS_HEADER = [
    "date", "weight_kg", "waist_cm", "vo2max", "resting_hr",
    # daily health (Garmin): recovery, sleep, stress, energy, activity
    "hrv_ms", "hrv_status", "sleep_h", "sleep_score", "deep_sleep_h", "rem_sleep_h",
    "sleep_stress", "stress_avg", "body_battery_high", "body_battery_low",
    "body_battery_wake", "respiration_sleep", "spo2_avg", "spo2_low",
    "steps", "intensity_min", "active_kcal", "training_status",
    "bench_kg", "squat_kg", "deadlift_kg", "notes",
]


def load_env() -> None:
    """Minimal .env loader (no dependency). Only sets vars not already in env."""
    env_path = REPO / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)


def ask_for_mfa() -> str:
    return input("Enter Garmin MFA code: ").strip()


def connect():
    try:
        from garminconnect import Garmin
    except ImportError:
        sys.exit(
            "garminconnect not installed.\n"
            "Run:  python3 -m pip install -r requirements.txt"
        )

    email = os.environ.get("GARMIN_EMAIL")
    password = os.environ.get("GARMIN_PASSWORD")
    if not email or not password:
        sys.exit("Missing GARMIN_EMAIL / GARMIN_PASSWORD. Copy .env.example to .env and fill it in.")

    client = Garmin(email=email, password=password, prompt_mfa=ask_for_mfa)
    # Reuses cached tokens if present; only hits credentials/MFA when needed.
    client.login(TOKENSTORE)
    print(f"Logged in as: {getattr(client, 'display_name', email)}")
    return client


# ---------- metrics.csv handling ----------

def read_metrics() -> dict[str, dict]:
    rows: dict[str, dict] = {}
    if METRICS_CSV.exists():
        with METRICS_CSV.open(newline="") as f:
            for row in csv.DictReader(f):
                rows[row["date"]] = row
    return rows


def write_metrics(rows: dict[str, dict]) -> None:
    with METRICS_CSV.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=METRICS_HEADER)
        w.writeheader()
        for d in sorted(rows):
            w.writerow({k: rows[d].get(k, "") for k in METRICS_HEADER})


def merge_metric(rows: dict[str, dict], day: str, **vals) -> None:
    row = rows.get(day, {"date": day})
    for k, v in vals.items():
        if v not in (None, "", 0):
            # Don't clobber a manually entered value with an empty pull.
            row[k] = v
    rows[day] = row


def fetch_wellness(client, day: str, rows: dict[str, dict]) -> None:
    weight = vo2 = rhr = None
    try:
        bc = client.get_body_composition(day)
        items = (bc or {}).get("dateWeightList") or []
        if items and items[0].get("weight"):
            weight = round(items[0]["weight"] / 1000.0, 1)  # grams -> kg
    except Exception:
        pass
    try:
        mm = client.get_max_metrics(day)
        if isinstance(mm, list) and mm:
            gen = (mm[0].get("generic") or {})
            vo2 = gen.get("vo2MaxPreciseValue") or gen.get("vo2MaxValue")
    except Exception:
        pass
    try:
        rhr_data = client.get_rhr_day(day)
        metrics = (rhr_data or {}).get("allMetrics", {}).get("metricsMap", {})
        series = metrics.get("WELLNESS_RESTING_HEART_RATE") or []
        if series and series[0].get("value"):
            rhr = int(series[0]["value"])
    except Exception:
        pass
    if any(v is not None for v in (weight, vo2, rhr)):
        merge_metric(rows, day, weight_kg=weight, vo2max=vo2, resting_hr=rhr)
    merge_metric(rows, day, **fetch_health(client, day))


def _hours(secs):
    return round(secs / 3600.0, 1) if isinstance(secs, (int, float)) and secs > 0 else None


def fetch_health(client, day: str) -> dict:
    """Daily health beyond weight/VO2/RHR: HRV, sleep, stress, Body Battery,
    respiration, SpO2, steps, intensity minutes, training status.
    Every source is optional: devices/settings differ (e.g. SpO2 needs pulse ox on,
    Fenix 6 has no Training Readiness)."""
    out: dict = {}
    try:
        st = client.get_stats(day) or {}
        vig = st.get("vigorousIntensityMinutes") or 0
        mod = st.get("moderateIntensityMinutes") or 0
        out.update(
            stress_avg=st.get("averageStressLevel") if (st.get("averageStressLevel") or -1) >= 0 else None,
            body_battery_high=st.get("bodyBatteryHighestValue"),
            body_battery_low=st.get("bodyBatteryLowestValue"),
            body_battery_wake=st.get("bodyBatteryAtWakeTime"),
            steps=st.get("totalSteps"),
            intensity_min=(mod + 2 * vig) or None,  # Garmin counts vigorous double
            active_kcal=round(st["activeKilocalories"]) if st.get("activeKilocalories") else None,
            spo2_avg=st.get("averageSpo2"),
            spo2_low=st.get("lowestSpo2"),
        )
    except Exception:
        pass
    try:
        hrv = (client.get_hrv_data(day) or {}).get("hrvSummary") or {}
        out.update(hrv_ms=hrv.get("lastNightAvg"), hrv_status=hrv.get("status"))
    except Exception:
        pass
    try:
        sl = (client.get_sleep_data(day) or {}).get("dailySleepDTO") or {}
        score = ((sl.get("sleepScores") or {}).get("overall") or {}).get("value")
        out.update(
            sleep_h=_hours(sl.get("sleepTimeSeconds")),
            sleep_score=score,
            deep_sleep_h=_hours(sl.get("deepSleepSeconds")),
            rem_sleep_h=_hours(sl.get("remSleepSeconds")),
            sleep_stress=round(sl["avgSleepStress"]) if sl.get("avgSleepStress") else None,
            respiration_sleep=sl.get("averageRespirationValue"),
        )
        if out.get("spo2_avg") is None and sl.get("averageSpO2Value"):
            out.update(spo2_avg=sl.get("averageSpO2Value"), spo2_low=sl.get("lowestSpO2Value"))
    except Exception:
        pass
    try:
        ts = (client.get_training_status(day) or {}).get("mostRecentTrainingStatus") or {}
        latest = ts.get("latestTrainingStatusData") or {}
        for dev in latest.values():
            if isinstance(dev, dict) and dev.get("calendarDate") == day:
                phrase = dev.get("trainingStatusFeedbackPhrase") or dev.get("trainingStatus")
                if phrase:
                    out["training_status"] = str(phrase).split("_")[0] if str(phrase)[:1].isalpha() else phrase
                break
    except Exception:
        pass
    return {k: v for k, v in out.items() if v not in (None, "")}


# ---------- activity logging ----------

def log_path(day: str) -> Path:
    return LOGS_DIR / f"{day[:7]}.md"


def existing_activity_ids(month_file: Path) -> set[str]:
    if not month_file.exists():
        return set()
    ids = set()
    for line in month_file.read_text().splitlines():
        if "garmin:" in line:
            ids.add(line.split("garmin:")[1].split(")")[0].strip())
    return ids


def _stats_line(atype: str, dist_km: float, elev: int, dur_min: int, avg_hr) -> str:
    parts = []
    if dist_km:
        parts.append(f"{dist_km} km")
    if elev:
        parts.append(f"{elev} m climb")
    if dur_min:
        parts.append(f"{dur_min} min")
    if avg_hr:
        parts.append(f"avg HR {round(avg_hr)}")
    return ", ".join(parts) if parts else "no summary data"


def format_activity(a: dict) -> tuple[str, str, str]:
    aid = str(a.get("activityId", ""))
    start = a.get("startTimeLocal", "")  # "YYYY-MM-DD HH:MM:SS"
    day = start[:10] if start else date.today().isoformat()
    atype = (a.get("activityType") or {}).get("typeKey", "activity")
    dist_km = round((a.get("distance") or 0) / 1000.0, 1)
    dur_min = round((a.get("duration") or 0) / 60.0)
    elev = round(a.get("elevationGain") or 0)
    avg_hr = a.get("averageHR")
    stats = _stats_line(atype, dist_km, elev, dur_min, avg_hr)
    entry = f"- **{day} — {atype}**: {stats}. _(garmin:{aid})_"
    return day, entry, aid


STRENGTH_TYPES = ("strength_training", "indoor_cardio", "hiit")


def fetch_exercise_sets(client, activity_id) -> list[str]:
    """Return formatted 'Exercise: reps @ kg' lines for a strength activity.
    Empty list if none / unavailable. Consecutive sets of the same exercise
    are grouped onto one line."""
    try:
        data = client.get_activity_exercise_sets(activity_id)
    except Exception:
        return []
    raw = (data or {}).get("exerciseSets") or []
    grouped: list[tuple[str, list[str]]] = []
    for st in raw:
        if st.get("setType") != "ACTIVE":
            continue
        exs = st.get("exercises") or []
        name = ""
        if exs:
            name = exs[0].get("name") or exs[0].get("category") or ""
        name = (name or "exercise").replace("_", " ").title()
        reps = st.get("repetitionCount")
        wt = st.get("weight")
        wt_kg = round(wt / 1000.0, 1) if isinstance(wt, (int, float)) and wt > 0 else None
        if reps is None:
            continue
        piece = f"{reps}×{wt_kg:g}kg" if wt_kg else f"{reps} reps"
        if grouped and grouped[-1][0] == name:
            grouped[-1][1].append(piece)
        else:
            grouped.append((name, [piece]))
    return [f"  - {name}: {', '.join(pieces)}" for name, pieces in grouped]


def format_child_activity(child: dict, day: str, parent_id: str) -> tuple[str, str]:
    """Format one leg of a multi-sport activity. Uses its own garmin id so it
    dedupes independently, and tags the parent so they read as one session."""
    cid = str(child.get("activityId", ""))
    summary = child.get("summaryDTO") or {}
    atype = (child.get("activityTypeDTO") or {}).get("typeKey", "activity")
    dist_km = round((summary.get("distance") or 0) / 1000.0, 1)
    dur_min = round((summary.get("duration") or 0) / 60.0)
    elev = round(summary.get("elevationGain") or 0)
    avg_hr = summary.get("averageHR")
    stats = _stats_line(atype, dist_km, elev, dur_min, avg_hr)
    entry = (
        f"- **{day} — {atype}** (multisport): {stats}. "
        f"_(garmin:{cid})_ _(part-of:{parent_id})_"
    )
    return entry, cid


def expand_multisport(client, a: dict) -> list[dict] | None:
    """If activity is multi-sport, return its child activity detail dicts.
    Returns None for normal (non-multisport) activities."""
    atype = (a.get("activityType") or {}).get("typeKey", "")
    if "multi_sport" not in atype:
        return None
    aid = a.get("activityId")
    try:
        detail = client.get_activity(aid)
    except Exception:
        return None
    child_ids = (
        (detail.get("metadataDTO") or {}).get("childIds")
        or detail.get("childIds")
        or []
    )
    children = []
    for cid in child_ids:
        try:
            children.append(client.get_activity(cid))
        except Exception:
            continue
    return children or None


_ENTRY_DATE_RE = re.compile(r"^- \*\*(\d{4}-\d{2}-\d{2})")


def _split_entries(body: str) -> list[str]:
    """Split a month-file body into entry blocks. Each block starts with a
    '- **YYYY-MM-DD' line and includes its following indented lines (sets/notes)."""
    blocks: list[str] = []
    current: list[str] = []
    for line in body.splitlines():
        if line.startswith("- **"):
            if current:
                blocks.append("\n".join(current))
            current = [line]
        elif current:
            current.append(line)
    if current:
        blocks.append("\n".join(current))
    return blocks


def _entry_date(block: str) -> str:
    m = _ENTRY_DATE_RE.match(block)
    return m.group(1) if m else "0000-00-00"


def prepend_entries(month_file: Path, entries: list[str]) -> None:
    """Merge new entries with existing ones and rewrite the file sorted by date
    (newest first). Stable within a date so same-day ordering is preserved."""
    month_file.parent.mkdir(parents=True, exist_ok=True)
    header = f"# {month_file.stem}\n\n"
    existing_blocks: list[str] = []
    if month_file.exists():
        body = month_file.read_text()
        if body.startswith("# "):
            first_nl = body.find("\n\n")
            body = body[first_nl + 2:] if first_nl != -1 else ""
        existing_blocks = _split_entries(body)
    all_blocks = list(entries) + existing_blocks
    # Sort newest-first; stable sort keeps new-before-old within the same date.
    all_blocks.sort(key=_entry_date, reverse=True)
    month_file.write_text(header + "\n".join(b.rstrip() for b in all_blocks) + "\n")


def sync_activities(client, start: str, end: str, rows: dict[str, dict]) -> int:
    activities = client.get_activities_by_date(start, end) or []
    by_month: dict[Path, list[str]] = {}
    added = 0
    for a in activities:
        day, entry, aid = format_activity(a)
        mf = log_path(day)
        seen = existing_activity_ids(mf)

        children = expand_multisport(client, a)
        if children:
            # Log each leg (strength/cardio/etc.) instead of the opaque parent.
            for child in children:
                c_entry, cid = format_child_activity(child, day, aid)
                if cid and cid in seen:
                    continue
                ctype = (child.get("activityTypeDTO") or {}).get("typeKey", "")
                if any(t in ctype for t in STRENGTH_TYPES):
                    for line in fetch_exercise_sets(client, cid):
                        c_entry += "\n" + line
                by_month.setdefault(mf, []).append(c_entry)
                seen.add(cid)
                added += 1
            continue

        if aid and aid in seen:
            continue
        atype = (a.get("activityType") or {}).get("typeKey", "")
        if any(t in atype for t in STRENGTH_TYPES):
            for line in fetch_exercise_sets(client, aid):
                entry += "\n" + line
        by_month.setdefault(mf, []).append(entry)
        added += 1
    for mf, entries in by_month.items():
        prepend_entries(mf, entries)
    return added


def main() -> None:
    p = argparse.ArgumentParser(description="Sync Garmin Connect data into this repo.")
    p.add_argument("--days", type=int, default=7, help="Sync the last N days (default 7).")
    p.add_argument("--start", help="Start date YYYY-MM-DD (overrides --days).")
    p.add_argument("--end", help="End date YYYY-MM-DD (defaults to today).")
    args = p.parse_args()

    end = args.end or date.today().isoformat()
    if args.start:
        start = args.start
    else:
        start = (date.fromisoformat(end) - timedelta(days=args.days)).isoformat()

    load_env()
    client = connect()

    rows = read_metrics()

    # Wellness: one pull per day in range.
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    day = d0
    while day <= d1:
        fetch_wellness(client, day.isoformat(), rows)
        day += timedelta(days=1)
    write_metrics(rows)

    added = sync_activities(client, start, end, rows)
    print(f"Synced {start} .. {end}: {added} new activities logged, metrics.csv updated.")
    print("Note: strength set data is pulled when you log lifts in the Garmin app; sessions logged elsewhere still need manual entry.")


if __name__ == "__main__":
    main()
