# AGENTS.md

Personal fitness & health tracker for the repo owner. Data-first: the content is Markdown + CSV. The only code is one local sync script (`sync.py`). Agent role: log sessions, plan training, track metrics, analyze progress.

## Repository shape

- `profile.md` — owner baseline (stats, history, goals). Read this first every session.
- `logs/` — dated session logs. One file per month: `logs/YYYY-MM.md`.
- `metrics.csv` — time series of body + performance metrics (see header row for schema).
- `plans/` — training/nutrition plans as Markdown.
- `sync.py` — pulls activities + wellness from Garmin Connect into `metrics.csv` and `logs/`.
- `imports/` — drop zone for Garmin/Strava bulk-export archives to parse (gitignored).

Create any of these on first use if missing. Keep it flat; don't over-engineer directory structure.

## Garmin sync

- Data comes from Garmin Connect (owner tracks everything there; Strava free tier adds nothing).
- Setup (Homebrew Python blocks global pip — use the venv): `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`. Then copy `.env.example` → `.env` and fill in credentials.
- Run with the venv interpreter: `.venv/bin/python sync.py` (last 7 days) or `.venv/bin/python sync.py --days 30` / `--start --end`.
- Credentials live only in `.env` (gitignored) — never paste them into chat. Auth tokens cache in `~/.garminconnect`, so MFA is prompted once.
- `sync.py` also writes daily health to `metrics.csv`: HRV (+ status), sleep (hours, score, deep/REM, sleep stress, respiration), stress avg, Body Battery (high/low/at wake), SpO2 (empty while pulse ox is off on the watch), steps, intensity minutes, active kcal, training status. Fenix 6 has no Training Readiness. Readiness rule of thumb: resting HR ≥ 5 above usual or HRV clearly below the 7-day average → swap a hard session for easy.
- `sync.py` dedupes activities by `_(garmin:<id>)_` marker in log lines and never overwrites a manually-entered metric with an empty pull.
- **Garmin captures strength sets (exercise/reps/weight) when the owner logs the workout in the Garmin app** — `sync.py` pulls these via `get_activity_exercise_sets` and writes them under the session in the monthly log. Sessions NOT logged in the app (or grip work Garmin has no exercise for) still need manual entry + RPE, which Garmin never records.

## Intervals.icu

- Training calendar (planned sessions, FTP, power curves) lives in Intervals.icu and syncs to MyWhoosh / Rouvy. `plans/training-plan.md` explains the plan; Intervals holds the sessions.
- The Intervals MCP connector is gated (owner is on the free plan). **Use `intervals.py`** (stdlib only, `python3 intervals.py ...`): it loads `INTERVALS_API_KEY` from `.env` itself and never prints it, so the agent never touches `.env` (blocked by the safety hook) and the key never appears in commands or chat. Run `python3 intervals.py -h` for all commands:
  - `athlete` (FTP, zones, sport settings) · `activities --days N` · `activity ID` (full detail + intervals) · `streams ID --every 60` (per-minute power/HR/cadence/torque…; `--raw` = per second)
  - `wellness --days N` (resting HR, HRV, sleep, steps, weight — synced from Garmin) · `fitness --days N` (CTL/ATL/form) · `events --oldest --newest` (planned calendar) · `curves --kind power|hr|pace` · `gear`
  - `dump --days N` → everything incl. per-second streams into `imports/intervals/` (gitignored)
  - `raw METHOD PATH [--data body.json]` for anything else, including calendar writes (`PUT /athlete/0/events/<id>`, `POST /athlete/0/events`).
- Data sources in Intervals: Garmin (outdoor rides, lifting, wellness), MyWhoosh / Rouvy / Zwift (indoor rides with power). Garmin wellness in Intervals is limited to RHR, HRV, sleep, steps, floors, occasional weight/VO2max — no stress/Body Battery/SpO2 — those come from `sync.py` into `metrics.csv`.
- Workout text gotchas: a repeat block (`3x`) needs a blank line before it; never put numbers in step cue text (`160s` parses as 160 seconds, `+5 W` as power).
- VO2 Max targets are fixed watts on purpose (don't rescale with FTP). Preview bulk calendar changes before applying.

## Git push

The repo belongs to the personal GitHub account `Stepa4man`, but the machine's active `gh` account is the work account `sfurman-techdivision` (403 on push). Push by switching temporarily and always switching back:

```
gh auth switch -u Stepa4man && git push; rc=$?; gh auth switch -u sfurman-techdivision; exit $rc
```

Never leave `Stepa4man` as the active account, and don't change global git/gh config.

## Conventions

- Dates: `YYYY-MM-DD`. Weight in kg, distance in km, height in cm.
- Log entries: append, never rewrite history. Newest at top of the monthly file.
- When logging a workout, capture: date, type (gym/crossfit/enduro/ebike/other), key lifts or ride stats, RPE or how it felt, notes.
- Append body metrics to `metrics.csv` (weight, waist, VO2max, notable PRs) rather than burying them in prose.

## Owner context (verify against `profile.md`; that file is source of truth)

- DOB 1986-12-08. 185 cm, ~120 kg. Muscular with visceral/waist fat, round belly. Long torso, shorter limbs.
- Background: combat sports (main), basketball, volleyball. Now primarily enduro MTB / e-MTB (most Sundays), occasional CrossFit, inconsistent gym.
- Baselines: VO2max 35. Bench 140×2, squat 190×1, deadlift 200×1. **Grip endurance is a known weakness.**
- Married; son (DOB 2023-01-20) who also likes bikes — family-friendly / weekend-time constraints matter for planning.

## Goal

Priority order (updated 2026-12-15, details in `plans/training-plan.md`): (1) lose weight gradually (~0.5 kg/week) while keeping muscle, (2) climb the local trail lap 3× with few stops, (3) long enduro days fresh on top, (4) bench 180×2 — lower priority, hold 160+ during the cut. Fold grip work into existing sessions.

## Working notes for the agent

- Strength is high but VO2max (35) and body fat are the limiters — bias cardio/conditioning and diet advice accordingly, don't just add lifting volume.
- Programming must fit an inconsistent schedule with a toddler: prefer flexible, low-friction plans over rigid splits.
- Health/training advice: be direct and evidence-based. Flag anything that needs a doctor rather than guessing.
