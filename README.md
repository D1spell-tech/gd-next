# GD Next

**GD Next** is a local-first Geometry Dash profile analyzer and level progression recommender.
The project is at an early prototype stage (`0.1.0`). It currently imports a Windows
`CCGameManager.dat` save and creates a transparent baseline recommendation from the GDDP
main demon progression ladder.

## Why this project exists

The goal is not to make another generic demon list. GD Next should answer:

> Given the levels I have actually completed, my current progress, and the skills I demonstrate,
> what should I play next — and why?

The long-term target is an explainable personal profile with three recommendation lanes:

- **Comfort** — achievable levels around the player's current demonstrated range.
- **Stretch** — levels that add a manageable new difficulty or skill demand.
- **Reach** — ambitious goals, not random difficulty spikes.

## Current prototype

- Reads Windows `CCGameManager.dat` without modifying it.
- Decrypts the Windows save format (XOR `0x0B` → URL-safe Base64 → GZip → XML).
- Extracts online level completions (`GS_completed`, `c_<levelID>`), official completions,
  best percentages (`GS_7`), and selected profile statistics (`GS_value`).
- Reads `GLM_03` online-level records to identify already-played levels and import their
  per-level attempt totals plus normal/practice best percentages.
- Downloads and caches the public GDDP `main-list.json` and `skill-badges.json` files.
- Reports the current GDDP tier and separates suggestions into **Finish first**, **Comfort**,
  **Stretch**, and **Reach**.
- Runs locally; no profile or save data is uploaded.

**Important limitation:** this first recommender uses GDDP tier membership only. It does not
claim to know a player's Wave/Ship/Timing ability yet. Per-level skill ratings must be fetched
from GDDL and combined with completion evidence before skill-specific recommendations are
trustworthy.

The save contains per-level attempt totals and best percentages, but not the full sequence
of attempts or exact death positions. Fine-grained practice analytics would require an
optional Geode telemetry mod or manual feedback inside GD Next.

## Requirements

- Windows Geometry Dash save file (Windows save format is supported first).
- Python 3.11 or newer.
- Internet access for the initial GDDP catalog sync. Analysis itself uses the local cached catalog.

## Install for development

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

## First run

Download the curated progression catalog:

```powershell
gdnext sync-catalog
```

Analyze the default Windows save location:

```powershell
gdnext analyze
```

Or pass a copied save file explicitly:

```powershell
gdnext analyze "C:\Users\you\AppData\Local\GeometryDash\CCGameManager.dat"
```

Machine-readable output:

```powershell
gdnext analyze --json
```

The analyzer only reads the save. It does not write to the Geometry Dash directory.

## Related existing functionality

GDDL already offers a save-file importer on its submission settings page. The browser parses the
save locally and previews played levels; only after the user clicks Import are level IDs,
percentages, and attempt counts sent to GDDL. GD Next has a different goal: a standalone local
recommender that keeps the imported profile on the user's machine and works from a cached catalog.

## Data sources

- [GDDP mod database](https://github.com/Minemaker0430/gddp-mod-database) — tier order,
  tier requirements, level IDs, and skill-badge vocabulary.
- [GDDL API documentation](https://gdladder.com/api/docs) — planned source for current
  demon metadata, level tags, and player skill information. The documented base rate limit is
  100 requests per minute; the client will cache responses and stay well below it.
- [AREDL API](https://api.aredl.net/v2/docs) — planned specialist source for extreme demons.
- [GD Docs: save encryption](https://github.com/gd-programming/gd.docs/blob/main/docs/topics/localfiles_encrypt_decrypt.md)
  and [game-save fields](https://boomlings.dev/resources/client/gamesave/GS_Value) — save parsing references.

The project intentionally does not depend on the GDBrowser proxy for core data. Its own API
documentation warns that it is slow/unreliable and may be removed.

## Roadmap

### 0.1 — Save import and baseline progression

- [x] Windows save decryption and XML parsing
- [x] Read completed online/official levels, played-level records, attempts, and best progress
- [x] Sync GDDP main progression catalog
- [x] Transparent Finish / Comfort / Stretch / Reach baseline
- [x] Parser and recommender tests

### 0.2 — Real level metadata and skill profile

- [ ] GDDL API client with caching, throttling, and schema validation
- [ ] Resolve level names, creator, difficulty, demon tier, and skill ratings
- [ ] Build a weighted skill profile from completed levels
- [ ] Avoid false precision: distinguish observed evidence from inferred skill
- [ ] Add profile confidence and explain every recommendation

### 0.3 — Personal feedback

- [ ] Mark a recommendation as played, completed, too easy, too hard, or disliked
- [ ] Store user feedback in local SQLite
- [ ] Re-rank candidates using feedback and recency
- [ ] Preserve manual overrides and exclusions

### 0.4 — Desktop interface

- [ ] Local desktop UI with profile overview and recommendation cards
- [ ] Searchable level catalog and filters
- [ ] One-click copy of level IDs and links to trusted level pages
- [ ] Optional import of a Geode attempt-history export

### 0.5 — Optional telemetry companion

- [ ] Separate Geode mod for attempt/death section statistics
- [ ] Explicit opt-in; local-only storage/export
- [ ] No changes to gameplay or save files

## Development

Run tests:

```powershell
python -m pip install -e ".[dev]"
python -m pytest
```

## Privacy

GD Next is local-first. The prototype only contacts GitHub's raw-content host when you run
`sync-catalog`. It never uploads `CCGameManager.dat`, your username, completed levels, or
recommendations. Do not commit save files, exported profile data, or personal telemetry.

## License

MIT. Geometry Dash and all associated game assets and names belong to their respective owners.
