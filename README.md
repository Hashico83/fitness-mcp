# fitness-mcp

Local MCP server that gives Claude your Garmin data and lets Claude push structured workouts back to your watch, using Intervals.icu (free) as the bridge.

```
Watch → Garmin Connect → Intervals.icu → fitness-mcp ↔ Claude
Claude → fitness-mcp → Intervals.icu calendar → Garmin Connect → Watch
```

## Setup

1. Intervals.icu → Settings → Connections → Garmin Connect: connect it and enable both download (activities, wellness) and upload of planned workouts.
2. Copy `.env.example` to `.env` and fill in `INTERVALS_ATHLETE_ID` and `INTERVALS_API_KEY` (Settings → Developer Settings).
3. Install and smoke-test:

```bash
cd ~/Developer/fitness
uv sync
uv run python scripts/smoke_test.py
```

4. Add to `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "fitness": {
      "command": "uv",
      "args": [
        "--directory",
        "/Users/<user>/Developer/fitness",
        "run",
        "fitness-mcp"
      ]
    }
  }
}
```

Credentials are read from `.env`, so they stay out of the Claude config. Restart Claude Desktop.

## Tools

| Tool                | Purpose                                    |
| ------------------- | ------------------------------------------ |
| `training_status`   | CTL / ATL / TSB and 7-day load             |
| `recent_activities` | Completed activities, last N days          |
| `wellness`          | HRV, resting HR, sleep, CTL/ATL per day    |
| `planned_workouts`  | Workouts already on the calendar           |
| `create_workout`    | Add a structured workout (syncs to Garmin) |
| `delete_workout`    | Remove a planned workout                   |
| `fit_summaries`     | Fallback: parse `.fit` files in `FIT_DIR`  |

## Example prompt

> Check my training status and last 14 days of activities and wellness. Plan the next 5 days of running toward a half marathon, then create each workout on the calendar.

## Workout step syntax

```
Warmup
- 10m Z2 Pace
Main Set 4x
- 4m Z4 Pace
- 2m Z1 Pace
Cooldown
- 10m Z1 Pace
```

Targets: `Z2 HR`, `75% LTHR`, `5:00/km Pace`, `88%` (FTP), `250w`.

## Known risk

Garmin's updated developer terms may stop Intervals.icu returning Garmin-sourced data through its API. Workout push is unaffected. If reads break, export `.fit` files from Garmin Connect into `FIT_DIR` and use `fit_summaries`.
