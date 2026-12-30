# Changelog

## 0.2.2 — Progression-aware GDDL sync

- Prioritized completed-level lookups, followed by the player's current GDDP tier and the next two tiers.
- Shared current-tier detection between baseline recommendations, personalized recommendations, and synchronization.
- Added tests for active-tier prioritization and tier-window selection.
- Added Python 3.15 to the CI matrix.

## 0.2.1 — Profile coverage and packaging fixes

- Added optional synchronization of completed online level IDs from the local save; these IDs are fetched first.
- Added a minimum evidence threshold before personalized recommendations replace the GDDP baseline.
- Added explicit profile evidence quality and coverage messaging.
- Replaced deprecated setuptools license metadata with the SPDX expression GPL-3.0-only.
- Updated Windows setup instructions to use the active `python` interpreter instead of requiring a registered Python 3.11 launcher runtime.
- Added Python 3.14 to the CI matrix.

## 0.2.0 — GDDL skill profile

- Licensed the project under GNU GPL version 3 only (GPL-3.0-only).

- Added a rate-limited GDDL v4 client for public level ratings and skill-tag votes.
- Added resumable, atomic caching for the curated GDDP main-tier level IDs.
- Added weighted per-skill estimates from the player's completed levels.
- Added confidence-aware Comfort, Stretch, and Reach ranking with transparent explanations.
- Preserved the GDDP baseline when personalized GDDL coverage is unavailable.
- Added fixture-based tests for API v4 parsing, caching, skill estimation, and recommendation ranking.

## 0.1.0 — Save import and GDDP baseline

- Added read-only Windows `CCGameManager.dat` decoding and profile extraction.
- Added GDDP main-tier synchronization and baseline progression recommendations.
