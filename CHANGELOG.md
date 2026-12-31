# Changelog

## 0.6.2 — Telemetry consistency and cautious practice themes

- Added a normal-mode repeatability score from the interquartile range of the latest 5–20 retained full-run reaches per online level.
- Excluded practice-mode attempts, abandoned runs, and checkpoint starts from the consistency calculation.
- Added cross-level practice themes only when the same dominant community GDDL tag appears on at least three online levels with repeated normal-mode hotspots.
- Exposed consistency and practice themes in the CLI, structured analysis report, and desktop Practice data tab.
- Documented that repeatability is not a skill score and community tags do not identify the mechanic responsible for a specific death interval.
- Added regression tests for evidence thresholds and practice-data separation.

## 0.6.1 — GDDP-first recommendation balance

- Kept GDDP as the primary source in Comfort, Stretch, and Reach when enough eligible curated candidates exist.
- Limited the five-item lanes to at most two GDDL Discovery recommendations, with remaining slots backfilled from GDDP first.
- Preserved Discovery-only fallback when no eligible GDDP candidates are available.
- Added regression coverage for source balance across all three lanes.

## 0.6.0 — Attempt-aware progression

- Added normal-mode-only best-progress merging from local telemetry into Finish First.
- Practice-only progress no longer advances progression or makes a level appear nearly completed.
- Added repeatable normal-mode death-zone focus when an interval has at least three reaches and two deaths.
- Added GUI and CLI summaries that label these as observed practice signals, not mechanical-skill diagnoses.
- Added tests for normal/practice separation and evidence thresholds.

## 0.5.0 — Local practice telemetry import

- Added a validated, idempotent importer for Practice Coach v1 `saved.json` exports.
- Added a separate SQLite telemetry archive that preserves lifetime counters and deduplicated retained attempts.
- Distinguished deaths, completions, abandoned runs, practice attempts, and normal-mode completions.
- Added preliminary 5%-wide death-hotspot summaries, CLI import/summary commands, and a Practice data GUI tab.
- Merged online attempts and retained normal-mode clears into the in-memory profile without writing to the Geometry Dash save.
- Documented the local telemetry interchange format and privacy boundaries.

## 0.4.0 — Desktop GUI preview

- Added a UI-agnostic application service returning structured analysis reports for multiple front ends.
- Added an optional PySide6 desktop window with player overview and Finish First / Comfort / Stretch / Reach tabs.
- Added local catalog search with GDDP / discovery filters, ID copying, verified GDDL level-page links for cached records, per-level feedback actions, notes, and manual rank adjustments.
- Kept PySide6 optional so CLI-only installations do not install GUI dependencies.

## 0.3.0 — Local player feedback

- Added local SQLite storage for played/completed status, difficulty feedback, preferences, private notes, and ranking adjustments.
- Added `gdnext feedback set/show/list/clear`; partial updates preserve fields not explicitly changed.
- Merged manually marked played/completed levels into the in-memory profile without writing to the Geometry Dash save.
- Excluded disliked levels and applied liked/manual ranking adjustments to baseline and personalized recommendations.
- Added evidence-shrunk per-skill nudges from too-easy/too-hard feedback.
- Added tests for storage, validation, profile merging, exclusions, and ranking behavior.

## 0.2.3 — Catalog verification and GDDL discovery

- Added `gdnext verify-cache` to audit unique GDDP IDs, fresh/rated/tagged coverage, and candidate coverage across Comfort / Stretch / Reach.
- Added a resumable, bounded public GDDL search sample sorted by popularity and restricted to rated solo demons.
- Mixed discovered GDDL candidates outside GDDP into all three personalized lanes without duplicating a discovery level across lanes.
- Prioritized metadata sync order as completed IDs, active GDDP tiers, the remaining GDDP catalog, then discovery IDs.
- Added tests for v4 search pagination, discovery resume/deduplication, lane ranking, and cache audit.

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
