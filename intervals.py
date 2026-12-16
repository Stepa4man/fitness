#!/usr/bin/env python3
"""
Intervals.icu API helper for this repo.

Intervals.icu aggregates everything: Garmin (activities, wellness: resting HR,
HRV, sleep, weight, steps, ...), MyWhoosh, Rouvy, Zwift (indoor rides with
power), plus the planned training calendar.

The API key is read from .env (INTERVALS_API_KEY) by this script itself and is
never printed. Agents call this script instead of touching .env.

Output is JSON on stdout (use --out FILE to write a file instead).

Usage (run with the venv or system python, stdlib only):
    python3 intervals.py athlete                      # profile, FTP, zones, sport settings
    python3 intervals.py activities --days 14         # activity summaries
    python3 intervals.py activity i223306779          # full detail incl. intervals/laps
    python3 intervals.py streams i223306779 --every 60   # per-minute power/HR/cadence/...
    python3 intervals.py streams i223306779 --raw     # every second, all stream types
    python3 intervals.py wellness --days 30           # resting HR, HRV, sleep, weight, CTL/ATL ...
    python3 intervals.py fitness --days 42            # fitness/fatigue/form per day
    python3 intervals.py events --oldest 2027-01-11 --newest 2027-01-17   # planned calendar
    python3 intervals.py curves --kind power --curves 42d,1y   # power curve (also hr, pace)
    python3 intervals.py gear
    python3 intervals.py dump --days 30               # everything incl. per-second streams -> imports/intervals/
    python3 intervals.py raw GET "/athlete/0/activities?oldest=2026-12-01"
    python3 intervals.py raw PUT /athlete/0/events/123 --data body.json   # write (calendar etc.)

Dates: YYYY-MM-DD. Without dates, --days N counts back from today (default 7).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent
BASE = "https://intervals.icu/api/v1"
ATHLETE = "0"  # 0 = owner of the API key
USER_AGENT = "fitness-repo-intervals/1.0"  # default urllib UA gets 403
DUMP_DIR = REPO / "imports" / "intervals"  # imports/ is gitignored


def load_env() -> None:
    """Minimal .env loader (same as sync.py). Only sets vars not already in env."""
    env_path = REPO / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def _auth() -> str:
    load_env()
    key = os.environ.get("INTERVALS_API_KEY")
    if not key:
        sys.exit("Missing INTERVALS_API_KEY. Add it to .env (Intervals.icu > Settings > Developer Settings).")
    return "Basic " + base64.b64encode(f"API_KEY:{key}".encode()).decode()


def api(method: str, path: str, body=None, params: dict | None = None):
    if not path.startswith("/"):
        path = "/" + path
    url = BASE + path
    if params:
        q = {k: v for k, v in params.items() if v is not None}
        if q:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(q)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": _auth(),
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    })
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        msg = e.read().decode(errors="replace")[:500]
        sys.exit(f"HTTP {e.code} {method} {path}: {msg}")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw.decode(errors="replace")


# ---------- helpers ----------

def date_range(args) -> tuple[str, str]:
    newest = args.newest or date.today().isoformat()
    oldest = args.oldest or (date.fromisoformat(newest) - timedelta(days=args.days - 1)).isoformat()
    return oldest, newest


def emit(obj, args) -> None:
    text = json.dumps(obj, indent=None if args.compact else 2, ensure_ascii=False, default=str)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text)
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        print(text)


def streams_as_dict(sid: str, types: str | None = None) -> dict:
    params = {"types": types} if types else None
    data = api("GET", f"/activity/{sid}/streams", params=params) or []
    return {s["type"]: s.get("data") for s in data if isinstance(s, dict) and "type" in s}


def bucket_streams(streams: dict, every: int) -> list[dict]:
    """Average numeric streams over fixed windows (seconds = samples)."""
    n = max((len(v) for v in streams.values() if isinstance(v, list)), default=0)
    rows = []
    for start in range(0, n, every):
        row = {"t_start_s": start}
        for name, vals in streams.items():
            if not isinstance(vals, list) or name == "latlng":
                continue
            seg = [v for v in vals[start:start + every] if isinstance(v, (int, float)) and not isinstance(v, bool)]
            if not seg:
                continue
            if name in ("time", "distance"):
                row[name] = seg[-1]
            else:
                row[name] = round(sum(seg) / len(seg), 2)
                if name in ("watts", "heartrate"):
                    row[name + "_max"] = max(seg)
        rows.append(row)
    return rows


# ---------- commands ----------

def cmd_athlete(a):
    emit(api("GET", f"/athlete/{ATHLETE}"), a)


def cmd_activities(a):
    o, n = date_range(a)
    acts = api("GET", f"/athlete/{ATHLETE}/activities", params={"oldest": o, "newest": n}) or []
    if a.type:
        acts = [x for x in acts if x.get("type") in a.type.split(",")]
    emit(acts, a)


def cmd_activity(a):
    emit(api("GET", f"/activity/{a.id}", params={"intervals": "true"}), a)


def cmd_streams(a):
    s = streams_as_dict(a.id, a.types)
    emit(s if a.raw else bucket_streams(s, a.every), a)


def cmd_wellness(a):
    o, n = date_range(a)
    emit(api("GET", f"/athlete/{ATHLETE}/wellness", params={"oldest": o, "newest": n}), a)


def cmd_fitness(a):
    o, n = date_range(a)
    rows = api("GET", f"/athlete/{ATHLETE}/wellness", params={"oldest": o, "newest": n}) or []
    out = []
    for w in rows:
        ctl, atl = w.get("ctl"), w.get("atl")
        out.append({
            "date": w.get("id"),
            "fitness_ctl": round(ctl, 1) if ctl is not None else None,
            "fatigue_atl": round(atl, 1) if atl is not None else None,
            "form_tsb": round(ctl - atl, 1) if ctl is not None and atl is not None else None,
            "ramp_rate": w.get("rampRate"),
            "resting_hr": w.get("restingHR"),
            "hrv": w.get("hrv"),
            "sleep_h": round(w["sleepSecs"] / 3600, 1) if w.get("sleepSecs") else None,
            "weight": w.get("weight"),
        })
    emit(out, a)


def cmd_events(a):
    o, n = date_range(a)
    ev = api("GET", f"/athlete/{ATHLETE}/events", params={"oldest": o, "newest": n}) or []
    if a.category:
        ev = [e for e in ev if e.get("category") in a.category.split(",")]
    emit(ev, a)


def cmd_curves(a):
    path = {"power": "power-curves", "hr": "hr-curves", "pace": "pace-curves"}[a.kind]
    emit(api("GET", f"/athlete/{ATHLETE}/{path}", params={"type": a.type, "curves": a.curves}), a)


def cmd_gear(a):
    emit(api("GET", f"/athlete/{ATHLETE}/gear"), a)


def cmd_dump(a):
    """Everything for a date range, one folder per run (per-second streams included)."""
    o, n = date_range(a)
    out = Path(a.out_dir or DUMP_DIR / f"{o}_{n}")
    out.mkdir(parents=True, exist_ok=True)

    def save(name, obj):
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_text(json.dumps(obj, indent=1, ensure_ascii=False, default=str))

    save("athlete.json", api("GET", f"/athlete/{ATHLETE}"))
    save("wellness.json", api("GET", f"/athlete/{ATHLETE}/wellness", params={"oldest": o, "newest": n}))
    save("events.json", api("GET", f"/athlete/{ATHLETE}/events", params={"oldest": o, "newest": n}))
    save("gear.json", api("GET", f"/athlete/{ATHLETE}/gear"))
    for kind, path in (("power", "power-curves"), ("hr", "hr-curves")):
        save(f"curves_{kind}.json", api("GET", f"/athlete/{ATHLETE}/{path}",
                                        params={"type": "Ride", "curves": "42d,1y,all"}))
    acts = api("GET", f"/athlete/{ATHLETE}/activities", params={"oldest": o, "newest": n}) or []
    save("activities.json", acts)
    for x in acts:
        aid = x["id"]
        save(f"activities/{aid}.json", api("GET", f"/activity/{aid}", params={"intervals": "true"}))
        if not a.no_streams:
            save(f"activities/{aid}_streams.json", streams_as_dict(aid))
        print(f"  {x.get('start_date_local', '')[:10]} {x.get('type')} {x.get('name')}", file=sys.stderr)
    print(f"dumped {len(acts)} activities, wellness, events, curves -> {out}", file=sys.stderr)


def cmd_raw(a):
    body = None
    if a.data:
        body = json.load(sys.stdin if a.data == "-" else open(a.data))
    emit(api(a.method.upper(), a.path, body=body), a)


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--out", help="write JSON to this file instead of stdout")
    common.add_argument("--compact", action="store_true", help="single-line JSON")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    _sub = p.add_subparsers(dest="cmd", required=True)

    class _Sub:  # every subcommand accepts --out / --compact
        def add_parser(self, name, **kw):
            return _sub.add_parser(name, parents=[common], **kw)
    sub = _Sub()

    def ranged(sp, days=7):
        sp.add_argument("--oldest"); sp.add_argument("--newest")
        sp.add_argument("--days", type=int, default=days)
        return sp

    sub.add_parser("athlete").set_defaults(f=cmd_athlete)
    sp = ranged(sub.add_parser("activities")); sp.add_argument("--type", help="e.g. VirtualRide,Ride")
    sp.set_defaults(f=cmd_activities)
    sp = sub.add_parser("activity"); sp.add_argument("id"); sp.set_defaults(f=cmd_activity)
    sp = sub.add_parser("streams"); sp.add_argument("id")
    sp.add_argument("--types", help="comma list, e.g. watts,heartrate,cadence (default: all)")
    sp.add_argument("--every", type=int, default=60, help="bucket size in seconds (default 60)")
    sp.add_argument("--raw", action="store_true", help="per-second arrays, no bucketing")
    sp.set_defaults(f=cmd_streams)
    ranged(sub.add_parser("wellness"), 14).set_defaults(f=cmd_wellness)
    ranged(sub.add_parser("fitness"), 42).set_defaults(f=cmd_fitness)
    sp = ranged(sub.add_parser("events"), 14); sp.add_argument("--category", help="WORKOUT,NOTE,SICK,...")
    sp.set_defaults(f=cmd_events)
    sp = sub.add_parser("curves")
    sp.add_argument("--kind", choices=["power", "hr", "pace"], default="power")
    sp.add_argument("--type", default="Ride", help="sport setting type (Ride covers VirtualRide/MTB)")
    sp.add_argument("--curves", default="42d,1y,all")
    sp.set_defaults(f=cmd_curves)
    sub.add_parser("gear").set_defaults(f=cmd_gear)
    sp = ranged(sub.add_parser("dump"), 30); sp.add_argument("--out-dir")
    sp.add_argument("--no-streams", action="store_true"); sp.set_defaults(f=cmd_dump)
    sp = sub.add_parser("raw"); sp.add_argument("method"); sp.add_argument("path")
    sp.add_argument("--data", help="JSON body file, or - for stdin"); sp.set_defaults(f=cmd_raw)

    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
