"""Hit the Intervals.icu API with your .env credentials, outside of Claude.

Run:  uv run python scripts/smoke_test.py
"""
import json

from fitness_mcp import server

print("training_status:", json.dumps(server._status(), indent=2))
acts = server._activities(7)
print(f"recent_activities (7d): {len(acts)}")
for a in acts[:3]:
    print("  ", a.get("start_date_local"), a.get("type"), a.get("name"), a.get("icu_training_load"))
print("planned_workouts:", json.dumps(server._planned(7), indent=2))
