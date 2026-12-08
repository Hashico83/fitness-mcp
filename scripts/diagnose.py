"""Figure out why the API returns no data.

Run:  uv run python scripts/diagnose.py
"""
from collections import Counter
from datetime import date, timedelta

from fitness_mcp import server

c, AID = server._client, server.AID

# 1. Athlete profile: confirms the ID and shows connected services
r = c.get(f"/athlete/{AID}")
print("athlete:", r.status_code)
if r.ok:
    a = r.json()
    print("  name:", a.get("name"), "| id:", a.get("id"))
    print("  garmin connected:", bool(a.get("icu_garmin_health") or a.get("garmin_upload_workouts") is not None),
          "| upload workouts:", a.get("garmin_upload_workouts"))

# 2. Activities over a full year, raw: count + where they came from
today = date.today()
acts = c.get(f"/athlete/{AID}/activities",
             params={"oldest": (today - timedelta(days=365)).isoformat(), "newest": today.isoformat()}).json()
print(f"\nactivities (365d): {len(acts)}")
if acts:
    print("  by source:", dict(Counter(x.get("source") for x in acts)))
    latest = max(acts, key=lambda x: x.get("start_date_local") or "")
    print("  latest:", latest.get("start_date_local"), latest.get("type"), latest.get("name"))
    stubs = [x for x in acts if x.get("_note") or len(x) < 8]
    if stubs:
        print(f"  {len(stubs)} look like API stubs (data hidden). sample:", stubs[0])

# 3. Wellness over 90 days: any non-empty rows?
w = c.get(f"/athlete/{AID}/wellness",
          params={"oldest": (today - timedelta(days=90)).isoformat(), "newest": today.isoformat()}).json()
filled = [x for x in w if any(x.get(k) is not None for k in ("restingHR", "hrv", "sleepSecs", "ctl"))]
print(f"\nwellness rows (90d): {len(w)}, with data: {len(filled)}")
if filled:
    print("  latest:", {k: filled[-1].get(k) for k in ("id", "ctl", "atl", "restingHR", "hrv", "sleepSecs")})
