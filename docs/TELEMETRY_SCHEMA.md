# Local telemetry import contract

## Current supported input

GD Next 0.5.0 imports the local `saved.json` export produced by Practice Coach v1.

The file is a UTF-8 JSON object with:

- `v`: schema version, currently `1`.
- `levels`: an object keyed by a stable level key such as `online:123456`, `main:1`, or `local:h…`.

Each level record contains:

| Key | Meaning |
|---|---|
| `id` | Numeric Geometry Dash level ID; local entries may use 0 |
| `type` | `main`, `online`, or `local` |
| `name` | Level name |
| `nai` | Next attempt index |
| `tot` | Lifetime attempt count |
| `comp` | Lifetime completion count |
| `full` | Lifetime count of runs starting at 0% |
| `best` | Best recorded percentage |
| `lp` | Last-played Unix timestamp in milliseconds |
| `att` | Retained array of attempt records |

Each attempt in `att` uses:

| Key | Meaning |
|---|---|
| `i` | Per-level monotonically increasing attempt index |
| `s` | Start percentage/checkpoint |
| `d` | End percentage; for an abandon this is the furthest point reached |
| `c` | Completed the level |
| `p` | Practice mode |
| `ab` | Manually abandoned/restarted before a death |
| `t` | Unix timestamp in milliseconds |

A completed attempt is normalized to 100%. An abandoned run contributes reach but not a death. A death contributes a hotspot at its endpoint. Lifetime counters are kept separate from retained attempt records because exporters may cap detailed history while preserving totals.

## Storage and privacy

Import is a local, explicit operation:

```powershell
gdnext telemetry import "C:\path\to\saved.json"
gdnext telemetry summary
gdnext telemetry summary --level-id 123456
```

GD Next writes to `data/telemetry.sqlite3`; it never modifies the source export or `CCGameManager.dat`. The SHA-256 digest and per-level attempt indices make repeat imports idempotent. Importing data does not contact a network service.

Only if the user separately runs `sync-gddl --include-completed` may individual online IDs inferred from local normal-mode completions be sent as GDDL metadata lookups. Attempt history, timestamps, death positions, the export file, and the telemetry database are never sent.

The current importer supports Practice Coach v1. A future GD Next Geode companion should emit this documented contract and require explicit opt-in before collecting or exporting telemetry.
