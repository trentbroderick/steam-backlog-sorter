# Steam Library MCP Server

MCP server that connects Claude to your Steam game library hosted on Turso. Ask natural language questions about your 908-game backlog and get recommendations based on real data.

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
| `steam_get_recommendations` | Get personalized recommendations by device, mood, time, genre |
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
```

The graph is implemented with three `@materialize` tasks in
`prefect_flows.py`:

| Materialization task | Outputs | External dependencies |
|---|---|---|
| `sync_recent_assets` | games, achievements, sync log | recently played games, player achievements |
| `sync_new_games_assets` | games, achievements, sync log | owned games, player achievements, store details, reviews, Deck reports, HLTB estimates |
| `refresh_metadata_assets` | games, sync log | store details, reviews, Deck reports |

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
- "What are the best unplayed indie games I own?"
