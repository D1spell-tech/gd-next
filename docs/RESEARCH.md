# Reference review

Review date: 2026-12-30

## Projects

### [GDSkillCoach](https://github.com/Catchallcat5382/GDSkillCoach)

Windows Geode mod that tracks normal-mode gameplay, attempts, completions, best progress, death
percentages and (where exposed) the object responsible for a death. It computes a broad skill score
and recommends unfinished or cached online levels. The useful design lesson is to combine actual
play telemetry with a persistent local database. GD Next starts with a separate read-only save
analyzer and can later import optional Geode telemetry.

### [Practice Coach](https://github.com/TheRealJadenKwek/practice-coach)

Geode mod focused on practice analytics: death hotspots, consistency by section, recent attempts,
and adaptive goals. Its strongest idea is treating practice as measurable progress, not simply
counting deaths. This belongs in a later optional telemetry milestone, because the regular save file
does not expose a full sequence of attempts/deaths.

### [Geometry-Dash-Progression](https://github.com/natesherwood/Geometry-Dash-Progression)

Full-stack dashboard with manual completions/attempts, a 10-axis skill profile, and deterministic
Comfort / Stretch / Reach candidate shortlists. An optional LLM agent chooses among those candidates
and explains the recommendations. The important architecture lesson is to keep candidate generation
and ranking deterministic, then use an LLM only for constrained explanation or tie-breaking. The
repo documents GDDP and AREDL as its data inputs.

## Existing web tools

### [GDDL Demon Recommender (Chrome Web Store)](https://chromewebstore.google.com/detail/gddl-demon-recommender/mkfjpkpiddkmfacbljmidbghcdagoidj)

The closest direct competitor found in this review: it uses demon skill characteristics and player
progression to recommend levels. Therefore GD Next should not claim that skill-based GD
recommendations do not exist. Its differentiation should be a standalone local workflow: import the
save automatically, keep the full derived profile on-device, cache current metadata, and provide
clear explanations and user feedback.

### [GeometryDashLevel](https://geometrydashlevel.com/)

A manually curated level finder and progression planner. Useful ideas include filters for demon
difficulty, skill tags, mobile suitability and progression goals. It is not the same as an automatic
local save analyzer.

### GDDL's own save importer

[GDDL submission settings](https://gdladder.com/settings/submission) already accepts
`CCGameManager.dat`. Its browser parses the file locally and previews played levels; after the user
explicitly presses Import, level IDs, progress percentages and attempt counts are sent to GDDL.
GD Next's target is different: local recommendations from a locally retained profile, without
requiring the profile to be imported into a remote account.

## Data strategy

- **GDDP** provides a curated 16-tier demon progression list. The current `main-list.json` reviewed
  on 2026-12-30 contained 385 unique main-tier level IDs. The companion `skill-badges.json` is a
  62-entry vocabulary of badge/tag definitions; it does not itself assign per-level skill ratings.
- **GDDL** supplies public level ratings and community skill-tag votes. The official Geode
  integration currently uses API v4 routes `/api/levels/{id}` and `/api/levels/{id}/tags`, and
  switches to the v4 `tagId` response key from 2026-12-21. The published base limit is 100 requests
  per minute. GD Next enriches only curated GDDP IDs and spaces requests by 0.75 seconds.
- **AREDL** should supplement the catalog for extreme-demon data rather than define the whole pool.

## Reference that could not be verified

The current contents and recommendation behavior of [Recommendosu](https://recommendosu.com/) could
not be inspected through the available browser retrieval during this review. No claims about its
internal algorithm are made here. The product reference remains useful as the desired interaction
pattern: analyze an existing player profile and return a prioritized next set.
