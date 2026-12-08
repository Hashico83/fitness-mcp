"""
Local MCP server: Garmin data -> Claude, Claude workouts -> Garmin.

Route:  Garmin watch -> Garmin Connect -> Intervals.icu (auto-sync)
        Claude <-> this server <-> Intervals.icu API
        Planned workouts -> Intervals calendar -> Garmin Connect -> watch

Fallback for reads: FIT files exported from Garmin Connect into FIT_DIR,
parsed locally (no third-party API involved).

Env:
  INTERVALS_ATHLETE_ID   e.g. i123456  (Intervals: Settings -> Developer Settings)
  INTERVALS_API_KEY      personal API key (same page)
  FIT_DIR                optional, folder of exported .fit files
"""
from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastmcp import FastMCP

# Load .env from the project root (two levels up from this file) for local runs.
load_dotenv(Path(__file__).resolve().parents[2] / ".env")

mcp = FastMCP("garmin-via-intervals")

AID = os.environ["INTERVALS_ATHLETE_ID"]
_client = httpx.Client(
    base_url="https://intervals.icu/api/v1",
    auth=("API_KEY", os.environ["INTERVALS_API_KEY"]),
    timeout=30,
)

NAME_PREFIX = os.environ.get("WORKOUT_PREFIX", "Claude_")

ACTIVITY_FIELDS = (
    "id", "start_date_local", "type", "name", "moving_time", "distance",
    "average_heartrate", "max_heartrate", "icu_training_load", "icu_intensity",
    "average_speed", "icu_average_watts", "total_elevation_gain", "perceived_exertion",
)


def _get(path: str, **params):
    r = _client.get(path, params=params)
    r.raise_for_status()
    return r.json()


def _default_range(days: int) -> tuple[str, str]:
    today = date.today()
    return (today - timedelta(days=days)).isoformat(), (today + timedelta(days=1)).isoformat()


# ---------- reads ----------

WELLNESS_FIELDS = ("id", "ctl", "atl", "rampRate", "restingHR", "hrv", "sleepSecs",
                   "sleepScore", "weight", "readiness", "soreness", "fatigue")


def _activities(days: int) -> list[dict]:
    oldest, newest = _default_range(days)
    acts = _get(f"/athlete/{AID}/activities", oldest=oldest, newest=newest)
    return [{k: a.get(k) for k in ACTIVITY_FIELDS} for a in acts]


def _wellness(days: int) -> list[dict]:
    oldest, newest = _default_range(days)
    rows = _get(f"/athlete/{AID}/wellness", oldest=oldest, newest=newest)
    return [{k: r.get(k) for k in WELLNESS_FIELDS} for r in rows]


@mcp.tool()
def recent_activities(days: int = 14) -> list[dict]:
    """Completed activities for the last N days, trimmed to the useful fields."""
    return _activities(days)


@mcp.tool()
def wellness(days: int = 14) -> list[dict]:
    """Daily HRV, resting HR, sleep, weight, and fitness/fatigue (ctl/atl) for the last N days."""
    return _wellness(days)


def _status() -> dict:
    today_iso = date.today().isoformat()
    rows = [r for r in _wellness(7) if (r.get("id") or "") <= today_iso]
    today = rows[-1] if rows else {}
    ctl, atl = today.get("ctl"), today.get("atl")
    load_7d = sum((a.get("icu_training_load") or 0) for a in _activities(7))
    return {
        "date": today.get("id"),
        "ctl": ctl,
        "atl": atl,
        "tsb": round(ctl - atl, 1) if ctl is not None and atl is not None else None,
        "load_7d": load_7d,
    }


@mcp.tool()
def training_status() -> dict:
    """Today's fitness (CTL), fatigue (ATL), form (TSB = CTL - ATL) and 7-day load."""
    return _status()


def _planned(days_ahead: int) -> list[dict]:
    today = date.today()
    events = _get(
        f"/athlete/{AID}/events",
        oldest=today.isoformat(),
        newest=(today + timedelta(days=days_ahead)).isoformat(),
    )
    return [
        {k: e.get(k) for k in ("id", "start_date_local", "type", "name", "description")}
        for e in events if e.get("category") == "WORKOUT"
    ]


@mcp.tool()
def planned_workouts(days_ahead: int = 14) -> list[dict]:
    """Workouts already on the calendar for the next N days."""
    return _planned(days_ahead)


# ---------- per-activity detail ----------

def _pace(seconds: float | None, meters: float | None) -> str | None:
    if not seconds or not meters:
        return None
    spk = seconds / (meters / 1000)
    return f"{int(spk // 60)}:{int(spk % 60):02d}/km"


def _streams(activity_id: str, types: str) -> dict[str, list]:
    r = _client.get(f"/activity/{activity_id}/streams", params={"types": types})
    r.raise_for_status()
    body = r.json()
    # API returns a list of {"type": ..., "data": [...]}; tolerate a dict too.
    if isinstance(body, dict):
        return {k: v for k, v in body.items() if isinstance(v, list)}
    return {st.get("type"): st.get("data") or [] for st in body}


@mcp.tool()
def activity_intervals(activity_id: str) -> list[dict]:
    """
    Intervals.icu's detected intervals for one activity (work/recovery segments,
    e.g. each jog and walk of a run/walk), with HR and pace per segment.
    activity_id: the 'id' from recent_activities, e.g. 'i217622839'.
    """
    r = _client.get(f"/activity/{activity_id}/intervals")
    r.raise_for_status()
    body = r.json()
    rows = body.get("icu_intervals", []) if isinstance(body, dict) else body
    out = []
    for iv in rows:
        dist, secs = iv.get("distance"), iv.get("moving_time") or iv.get("elapsed_time")
        out.append({
            "type": iv.get("type"),
            "label": iv.get("label"),
            "distance_m": round(dist) if dist else None,
            "time_s": secs,
            "pace": _pace(secs, dist),
            "avg_hr": iv.get("average_heartrate"),
            "max_hr": iv.get("max_heartrate"),
        })
    return out


@mcp.tool()
def activity_splits(activity_id: str, split_m: int = 1000, hr_cap: int = 150) -> dict:
    """
    Per-distance splits computed from the raw time/distance/heartrate streams,
    plus total time spent above hr_cap.
    activity_id: the 'id' from recent_activities. split_m: split length in metres.
    """
    st = _streams(activity_id, "time,distance,heartrate")
    t, d, hr = st.get("time") or [], st.get("distance") or [], st.get("heartrate") or []
    n = min(len(t), len(d), len(hr))
    if n < 2:
        return {"error": "no time/distance/heartrate streams for this activity"}

    splits, start, next_mark = [], 0, split_m
    secs_above = 0.0
    for i in range(1, n):
        dt = (t[i] - t[i - 1]) if t[i] is not None and t[i - 1] is not None else 0
        if hr[i] is not None and hr[i] > hr_cap:
            secs_above += dt
        at_end = i == n - 1
        if (d[i] is not None and d[i] >= next_mark) or at_end:
            seg = [h for h in hr[start:i + 1] if h is not None]
            seg_d = (d[i] or 0) - (d[start] or 0)
            seg_t = (t[i] or 0) - (t[start] or 0)
            if seg_d > 50:  # skip a tiny trailing fragment
                splits.append({
                    "split": len(splits) + 1,
                    "distance_m": round(seg_d),
                    "time_s": round(seg_t),
                    "pace": _pace(seg_t, seg_d),
                    "avg_hr": round(sum(seg) / len(seg)) if seg else None,
                    "max_hr": max(seg) if seg else None,
                })
            start, next_mark = i, next_mark + split_m

    total_t = (t[n - 1] or 0) - (t[0] or 0)
    return {
        "splits": splits,
        "hr_cap": hr_cap,
        "time_above_cap_s": round(secs_above),
        "pct_time_above_cap": round(100 * secs_above / total_t, 1) if total_t else None,
    }


# ---------- writes ----------

@mcp.tool()
def create_workout(day: str, sport: str, name: str, steps: str) -> dict:
    """
    Put a structured workout on the calendar; Intervals.icu syncs it to Garmin Connect / watch.

    day:   YYYY-MM-DD
    sport: Run | Ride | Swim | WeightTraining | Walk ...
    steps: Intervals.icu workout text, one step per line, e.g.
             Warmup
             - 10m Z2 Pace
             Main Set 4x
             - 4m Z4 Pace
             - 2m Z1 Pace
             Cooldown
             - 10m Z1 Pace
           Targets can be HR ('Z2 HR', '75% LTHR'), pace ('Z3 Pace', '5:00/km Pace'),
           or power ('88%', '250w').
    """
    if not name.startswith(NAME_PREFIX):
        name = NAME_PREFIX + name
    r = _client.post(f"/athlete/{AID}/events", json={
        "category": "WORKOUT",
        "start_date_local": f"{day}T00:00:00",
        "type": sport,
        "name": name,
        "description": steps,
    })
    r.raise_for_status()
    e = r.json()
    return {"id": e.get("id"), "day": day, "name": e.get("name"), "sport": e.get("type")}


@mcp.tool()
def delete_workout(event_id: int) -> str:
    """Remove a planned workout (also removed from Garmin on next sync)."""
    _client.delete(f"/athlete/{AID}/events/{event_id}").raise_for_status()
    return f"deleted {event_id}"


# ---------- fallback: local FIT files ----------

@mcp.tool()
def fit_summaries(limit: int = 20) -> list[dict]:
    """
    Summaries from .fit files exported from Garmin Connect into FIT_DIR.
    Use if the Intervals.icu API ever stops returning Garmin-sourced activities.
    """
    fit_dir = os.environ.get("FIT_DIR")
    if not fit_dir:
        return [{"error": "FIT_DIR not set"}]
    import fitdecode  # lazy import; only needed for the fallback

    files = sorted(Path(fit_dir).glob("*.fit"), key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for f in files[:limit]:
        with fitdecode.FitReader(f) as fr:
            for frame in fr:
                if isinstance(frame, fitdecode.FitDataMessage) and frame.name == "session":
                    g = lambda n: frame.get_value(n, fallback=None)
                    out.append({
                        "file": f.name,
                        "start": str(g("start_time")),
                        "sport": str(g("sport")),
                        "duration_s": g("total_timer_time"),
                        "distance_m": g("total_distance"),
                        "avg_hr": g("avg_heart_rate"),
                        "max_hr": g("max_heart_rate"),
                        "training_load": g("training_load_peak"),
                    })
                    break
    return out


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
