# Steam Library MCP Server

MCP server that connects Claude to your Steam game library hosted on Turso. Ask natural language questions about a 1,000+ game backlog and get recommendations based on real data.

## Setup

### 1. Install dependencies

```bash
cd steam-library-mcp
pip install -e .
```

### 2. Configure Claude Desktop

Add this to your Claude Desktop config file:

**macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`
**Windows:** `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "steam-library": {
      "command": "python",
      "args": ["/path/to/steam-library-mcp/server.py"],
      "env": {
        "TURSO_URL": "your-turso-database-url",
        "TURSO_TOKEN": "your-turso-token-here",
        "STEAM_API_KEY": "your-steam-api-key"
      }
    }
  }
}
```

### 3. Restart Claude Desktop

The tools will appear automatically.

## Available Tools

| Tool | Description |
|------|-------------|
| `steam_search_games` | Search for games by name |
| `steam_query_library` | Filter games by genre, device, status, reviews, HLTB, etc. |
| `steam_get_recommendations` | Get personalized recommendations by device, mood, time, genre, explicit feedback, and recent gameplay trends |
| `steam_record_recommendation_feedback` | Record a selection, start, completion, rating, dismissal, abandonment, or “not tonight” signal; accepts `app_id` to disambiguate duplicate names |
| `steam_get_taste_profile` | Explain materialized genre preferences and recorded feedback counts |
| `steam_get_activity_digest` | Summarize games that are started, active, returned to, heavily played, or cooling off |
| `steam_get_game_timeline` | Show stored playtime and achievement deltas for one game |
| `steam_get_game_detail` | Deep dive into a specific game with achievement breakdown |
| `steam_get_stats` | Library statistics (overview, genres, completion, deck, backlog, playtime, recent) |
| `steam_update_game_status` | Mark games as completed, abandoned, or not interested |
| `steam_run_query` | Run custom SQL queries against the database |

## Scheduled database synchronization

`prefect_flows.py` wraps the existing sync tools as Prefect flows. The proposed
Serverless deployments in `prefect.yaml` use the managed `default-work-pool`:

| Deployment | Proposed schedule (`America/New_York`) |
|---|---|
| `daily-recent-games` | Daily at 6:00 AM |
| `daily-recommendation-learning` | Daily at 6:20 AM |
| `weekly-new-games` | Sunday at 6:30 AM |
| `biweekly-metadata-refresh` | Every 14 days at 7:00 AM, beginning August 3, 2026 |

The flows expect two Prefect Secret blocks:

- `steam-turso-token` → `TURSO_TOKEN`
- `steam-api-key` → `STEAM_API_KEY`

`TURSO_URL` and `STEAM_ID` are non-secret Serverless environment variables in
`prefect.yaml`. Secret values must never be committed to the repository.

### Asset lineage

The scheduled flows materialize the durable Turso tables they mutate and declare
the external services they consume. After a deployment runs, Prefect Cloud's
Assets view will assemble these declarations into one cross-flow graph.

```mermaid
flowchart LR
    recent["steam://player/recently-played-games"] --> recent_sync["daily recent sync"]
    player_ach["steam://player/achievements"] --> recent_sync
    recent_sync --> games["libsql://.../games"]
    recent_sync --> achievements["libsql://.../achievements"]
    recent_sync --> sync_log["libsql://.../sync-log"]
    recent_sync --> observations["libsql://.../gameplay-observations"]
    observations --> trends["libsql://.../gameplay-trends"]

    owned["steam://player/owned-games"] --> new_sync["weekly new-games sync"]
    player_ach --> new_sync
    store["steamstore://catalog/app-details"] --> new_sync
    reviews["steamstore://catalog/reviews"] --> new_sync
    deck["steamdeck://compatibility/reports"] --> new_sync
    hltb["howlongtobeat://game-time-estimates"] --> new_sync
    new_sync --> games
    new_sync --> achievements
    new_sync --> sync_log

    store --> metadata_sync["biweekly metadata refresh"]
    reviews --> metadata_sync
    deck --> metadata_sync
    metadata_sync --> games
    metadata_sync --> sync_log

    feedback["libsql://.../user-events"] --> learning["daily recommendation learning"]
    games --> learning
    learning --> preferences["libsql://.../player-preferences"]
    learning --> game_scores["libsql://.../game-scores"]
```

The graph is implemented with five `@materialize` tasks in
`prefect_flows.py`:

| Materialization task | Outputs | External dependencies |
|---|---|---|
| `sync_recent_assets` | games, achievements, sync log, gameplay observations | recently played games, player achievements |
| `materialize_gameplay_activity_features` | gameplay trends | gameplay observations |
| `sync_new_games_assets` | games, achievements, sync log | owned games, player achievements, store details, reviews, Deck reports, HLTB estimates |
| `refresh_metadata_assets` | games, sync log | store details, reviews, Deck reports |
| `materialize_recommendation_features` | player preferences, game scores | games, user events |

### Recommendation learning

`learning.py` owns the idempotent Phase 1 schema and deterministic scoring rules.
The MCP server appends recommendation exposures and explicit feedback to
`recommendation_runs`, `recommendation_candidates`, and `user_events`. It never
rewrites existing `games` or `achievements` rows as part of learning.

The supported feedback signals are `selected`, `started`, `completed`,
`thumbs_up`, `dismissed`, `abandoned`, and `not_tonight`. The daily learning flow
rebuilds `player_preferences` and `game_scores` from those append-only events.
Both tables are replaced in one atomic libSQL batch, so a failed rebuild rolls
back instead of exposing empty or partially refreshed features.
Genre and per-game adjustments are each bounded to ±15 points, and every
non-zero adjustment is included in the recommendation explanation.

### Passive gameplay activity

`activity.py` records immutable observations whenever the daily recent-games
sync detects a playtime or achievement change. The observation ID is derived
from the Steam state rather than the previous database state, so retrying a
partially completed sync cannot duplicate the same snapshot. The observation
insert and the corresponding `games` and `achievements` updates run in one
atomic libSQL batch.

After the daily sync, Prefect rebuilds `gameplay_trends` from those observations.
Rules are deterministic and expose their measured evidence:

| Trend | Rule | Recommendation score |
|---|---|---:|
| `started` | First positive playtime in the last 30 days | +1.5 |
| `active` | Positive playtime or achievement change in the last 7 days | +1.0 |
| `returned` | New activity after at least a 30-day observation gap | +2.0 |
| `jamming` | At least 3 active days or 300 minutes in the last 7 days | +3.0 |
| `cooling_off` | Last positive activity was 8 to 21 days ago | -0.5 |

Behavioral adjustments are capped at ±5 points and remain weaker than explicit
feedback. `cooling_off` does not mean abandoned; abandonment is recorded only
from explicit user feedback. Prefect tracks freshness and lineage, while Turso
stores the observation and trend rows queried by MCP.

Recommendation results persist the full analyzed candidate count plus the shown
candidates, base scores, personalized scores, rank, and reasons. Both text and
Prefab UI responses include a run identifier that can be passed back to
`steam_record_recommendation_feedback` for attribution.
When a run identifier is supplied, the server records feedback only if that
game was exposed in the referenced run. Duplicate exact names fail closed unless
the caller supplies the owned game's `app_id`.

The schema bootstrap uses only `CREATE TABLE IF NOT EXISTS` and
`CREATE INDEX IF NOT EXISTS`. It is safe to rerun, but applying it to Turso and
registering the new deployment are production writes and must be reviewed
separately from local verification.

Asset definitions include names, descriptions, and ownership metadata so they
are discoverable in Prefect Cloud. Custom URI schemes intentionally omit
hyphens because Prefect's asset-key validator only accepts URI-safe schemes.

Run the local verification suite with:

```bash
uv run python -m pytest -q
```

After reviewing the schedules, work pool, secret block names, and the full git
diff, create or update the Cloud deployments with:

```bash
uv run prefect deploy --all --no-prompt
```

That deployment command writes to Prefect Cloud; do not run it as part of local
verification.

## Example Questions

- "What should I play on my Steam Deck tonight?"
- "I have 2 hours, what can I knock out?"
- "What RPGs am I closest to finishing?"
- "What cult classics am I sleeping on?"
- "Show me my backlog stats"
- "What have I been playing lately?"
- "Show me my history with Balatro"
- "What are the best unplayed indie games I own?"
