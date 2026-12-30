# GD Next — architecture

## Product boundary

GD Next is a local-first desktop application. The local save and derived player profile stay on
this machine. Network access is limited to refreshing public level metadata and community ratings;
responses are cached locally. No account login or profile upload is required for the initial product.

## Data flow

```text
CCGameManager.dat
       |
       v
Windows save decoder --> typed local player profile
                              |
                              +--> completions / played levels / attempts / best %
                              |
GDDP catalog ----------------+
GDDL level metadata/tags -----+--> candidate pool --> deterministic ranker --> recommendations
AREDL extreme list -----------+          |                    |
                                         v                    v
                                    local cache       explanation + confidence
```

## Data-source responsibilities

- **Game save** — authoritative evidence about the local player's completed levels, played-level
  records, attempt totals, and saved best percentages. It does not provide a complete event timeline
  of every death.
- **GDDP** — curated progression tiers and their level IDs. It is suitable for a broad progression
  baseline, not a per-player skill model.
- **GDDL** — source for public demon ratings and community tag votes. GD Next currently targets
  API v4 `/api/levels/{id}` and `/tags` for the curated GDDP IDs. The local skill profile is
  derived from completed-level evidence; it is not fetched from a remote player profile.
- **AREDL** — specialist source for extreme demons, not the general candidate catalog.

## Recommendation policy

The ranker uses GDDP tiers to define bounded Comfort / Stretch / Reach pools, then uses GDDL ratings
and community tag shares to estimate how each candidate compares with the player's demonstrated
skill mix. For each skill, sparse completion evidence is shrunk toward the overall completed-level
rating. Tag votes describe level demands, not player ability; inferred strengths and gaps must be
shown with confidence and sample coverage. Any optional language model may explain or compare the
ranked candidates but must never invent level IDs.

The three lanes have different roles:

- **Comfort**: near the player's demonstrated progression, low surprise.
- **Stretch**: one controlled difficulty or skill increase.
- **Reach**: a deliberate longer-term goal with an explicit reason.

## Privacy and safety

- Never write to the Geometry Dash save directory.
- Never upload the save file or derived player profile. The opt-in `--include-completed` flag sends individual completed level IDs to GDDL as metadata lookups; the server can see those queried IDs.
- Keep downloaded public metadata separate from private player data. The local `data/` cache is
  excluded from Git.
- Make any future Geode telemetry companion optional and local-only by default.
- Never commit `.dat` saves, profile exports, tokens, or user-generated telemetry.
