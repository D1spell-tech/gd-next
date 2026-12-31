# GD Next — architecture

## Product boundary

GD Next is an internet-connected desktop client, not a hosted web service. Version 0.8.0 ships a native Rust/egui desktop front end with Windows setup and Linux Debian/portable packages. The Python core remains responsible for save parsing, API clients, local storage, telemetry import, and deterministic recommendations. No dedicated GD Next server is required for the initial product.

The client combines two kinds of data:

- Private player data is imported from the local Geometry Dash save and processed on the user's device.
- Public progression, rating, and skill-tag data is fetched from GDDP/GDDL and cached locally.

The application is not fully offline: network access is needed to download and refresh public catalogs. Once the needed data is cached, analysis and recommendation generation can run offline. The current import flow reads the save directly and does not require Geometry Dash credentials or an OAuth login.

## Data flow

```text
CCGameManager.dat
       |
       v
Windows save decoder --> typed local player profile
                              |
                              +--> completions / played levels / attempts / best %
                              |
GDDP public catalog ----------+--> catalog synchronizer --+
GDDL public ratings/tags ------+--> API + search client ----+--> local metadata cache
GDDL popular rated search -----+--> bounded discovery pool -+
AREDL extreme list ------------+                            |
                                                           v
                         local profile + metadata + feedback
                                           |
                                           v
                                 deterministic recommender
                                           |
                                           v
                                  CLI / Rust desktop GUI

Optional Geode companion --> explicit local telemetry export --+
```

## Data-source responsibilities

- **Game save** — evidence about the local player's completed levels, played-level records, attempt totals, and saved best percentages. It does not provide a complete event timeline of every death.
- **GDDP** — curated progression tiers and their level IDs. It is suitable for a broad progression baseline, not a per-player skill model.
- **GDDL** — source for public demon ratings and community tag votes. GD Next currently targets API v4 level and tag routes. The local skill profile is derived from completed-level evidence; it is not fetched from a remote player profile.
  With `--include-completed`, sync prioritizes completed-level IDs, then candidates from the current GDDP tier and the next two tiers. With `--include-discovery`, it also collects a bounded popularity-sorted sample of rated solo demons outside GDDP. The sample is resumed from `data/gddl-discovery.json`; every discovered ID is enriched through the same v4 level and tag routes.
- **AREDL** — planned specialist source for extreme demons, not the general candidate catalog.
- **Optional Geode companion** — emits a local Practice Coach-compatible attempt export after explicit opt-in. The Python core imports it into a separate SQLite archive; it remains separate from the game save and from remote API payloads.

## Application structure

- **Python core** owns save parsing, API clients, public metadata caching, profile estimation, feedback storage, and recommendation ranking.
- **SQLite feedback store** is local to `data/feedback.sqlite3`; it is read only by the client and is never part of API requests.
- **SQLite telemetry archive** is local to `data/telemetry.sqlite3`; Practice Coach v1 exports are imported only after an explicit user action. Attempt records are never sent to GDDL/GDDP.
- **Optional Geode companion** lives under `geode-companion/`. Its main consent setting defaults to false; when enabled it stores only level/attempt metadata in its own Geode saved-data file. It makes no network requests and does not read or modify `CCGameManager.dat`.
- **Application service** exposes structured analysis reports independently of the CLI and presentation layer.
- **CLI** remains useful for diagnostics, automation, and development.
- **Rust desktop GUI** invokes a bundled Python CLI sidecar without opening a Windows console (`CREATE_NO_WINDOW`); stdout/stderr are captured and long-running output is streamed into the UI. It uses structured JSON output for analysis, cache audits, feedback and telemetry. The GUI exposes every current CLI action: `sync-catalog`, all `sync-gddl` options, `verify-cache`, `analyze`, feedback set/show/list/clear, and telemetry import/summary. The local GDDP/GDDL catalog is browsable without making extra requests.
- **Geode companion** is a separate optional data-collection module. Its first integration should export a documented local JSON format that the desktop client can import. No cloud relay is needed.
- **Hosted backend** is out of scope for the initial desktop product. It would only become necessary for features such as cross-device cloud sync, shared profiles, or centralized accounts.

## Recommendation policy

The ranker uses GDDP tiers to define the progression baseline for Comfort / Stretch / Reach, then uses GDDL ratings and community tag shares to estimate how each candidate compares with the player's demonstrated skill mix. An optional bounded GDDL discovery pool adds candidates outside the curated tiers; each discovered level is assigned to at most one lane to avoid repeating the same suggestion. When at least three eligible GDDP candidates exist, a five-item lane reserves at least three slots for GDDP and uses up to two for discovery; unfilled slots are backfilled from remaining candidates, preferring GDDP. For each skill, sparse completion evidence is shrunk toward the overall completed-level rating. Tag votes describe level demands, not player ability; inferred strengths and gaps must be shown with confidence and sample coverage. Any optional language model may explain or compare the ranked candidates but must never invent level IDs.

Feedback is applied in distinct ways: played/completed marks update only the in-memory profile; disliked levels are excluded; liked levels receive a small ranking bonus; explicit ranking adjustments are added directly to fit scores. Too-easy/too-hard feedback contributes a bounded per-skill correction through normalized GDDL tag shares. Each observation is capped at half a GDDL rating point and shrunk toward zero with sparse evidence. Field-level updates preserve previously entered feedback.

Telemetry repeatability is calculated only from the latest 5–20 retained normal-mode full-run outcomes per online level. Practice-mode attempts, abandoned attempts, and checkpoint starts are excluded. The score is 100 minus the interquartile range of run end-progress percentages; it measures repeatability, not skill or completion probability. Cross-level practice themes require the same dominant GDDL tag on at least three distinct online levels with repeated normal-mode hotspots. A level-wide community tag is contextual metadata only; it cannot identify the mechanic responsible for a death in a particular section.

The three lanes have different roles:

- **Comfort**: near the player's demonstrated progression, low surprise.
- **Stretch**: one controlled difficulty or skill increase.
- **Reach**: a deliberate longer-term goal with an explicit reason.

## Privacy and safety

- Never write to the Geometry Dash save directory.
- Never upload the save file or derived player profile.
- The opt-in `--include-completed` flag sends individual completed level IDs to GDDL as metadata lookups; the service can see those queried IDs.
- The independent `--include-discovery` flag sends only generic public search parameters and does not access the local save.
- Keep downloaded public metadata separate from private player data. The local `data/` cache and SQLite feedback database are excluded from Git.
- Feedback and imported attempt history stay on the device; they are not included in GDDL/GDDP requests, the save file, or any upload. `--include-completed` may send individual online IDs inferred from local normal-mode clears, but never attempt timestamps, death positions, the export file, or the database.
- Any future Geode telemetry export must be explicit, local, and user-controlled by default.
- Never commit `.dat` saves, profile exports, tokens, or user-generated telemetry.
