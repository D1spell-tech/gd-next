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
- **GDDL** — candidate source for demon metadata, tier placement, level tags, and player skill
  aggregates. API responses must be schema-checked, cached, and rate-limited.
- **AREDL** — specialist source for extreme demons, not the general candidate catalog.

## Recommendation policy

The first release is intentionally transparent and uses GDDP tiers only. The next iteration should
build a profile from skill ratings attached to levels the player has completed, while distinguishing
observed evidence from inferred ability. It should not treat a level's tags as proof that the player
is strong or weak at that skill. The ranker will produce a bounded candidate shortlist; any optional
language model may explain or compare those candidates but must never invent level IDs.

The three lanes have different roles:

- **Comfort**: near the player's demonstrated progression, low surprise.
- **Stretch**: one controlled difficulty or skill increase.
- **Reach**: a deliberate longer-term goal with an explicit reason.

## Privacy and safety

- Never write to the Geometry Dash save directory.
- Never upload the save file or player profile.
- Keep downloaded public metadata separate from private player data.
- Make any future Geode telemetry companion optional and local-only by default.
- Never commit `.dat` saves, profile exports, tokens, or user-generated telemetry.
