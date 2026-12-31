# Submitting GD Next Telemetry to the Geode Index

**Status: prepared, not yet listed.**

The Geode publishing process requires a maintainer to authenticate with GitHub on the Geode website, submit a direct `.geode` download URL, and wait for index administrator approval. This repository cannot complete that authenticated submission on the maintainer's behalf.

## Source and release

- Mod ID: `d1spell.gdnext-telemetry`
- Source code: https://github.com/D1spell-tech/gd-next/tree/main/geode-companion
- Current companion release: https://github.com/D1spell-tech/gd-next/releases/tag/gdnext-telemetry-v0.1.3

## Compatibility matrix

| Geometry Dash | Geode SDK | Operating system | Release asset |
|---|---|---|---|
| 2.2081 | 5.11.2 | Windows x64 | `gdnext-telemetry-win-gd2081.geode` |
| 2.2081 | 5.11.2 | Android 64-bit | `gdnext-telemetry-android64-gd2081.geode` |
| 2.2091 | 6.2.0 | Windows x64 | `gdnext-telemetry-win-gd2091.geode` |
| 2.2091 | 6.2.0 | Android 64-bit | `gdnext-telemetry-android64-gd2091.geode` |

## Submission steps

1. Open [geode-sdk.org](https://geode-sdk.org/) and sign in using the maintainer's GitHub account.
2. Open the maintainer profile page.
3. In **Submit a new mod**, provide a direct download URL to the appropriate `.geode` asset from the release above and the public source repository.
4. Follow the site's validation prompts and wait for an index administrator to review the submission.
5. After approval, publish each mod update as a new immutable GitHub release and submit its new direct package URL using the Geode Index update flow.

The current publishing instructions are maintained at https://github.com/geode-sdk/docs/blob/main/mods/publishing.md.

## Keep GitHub release assets

Do **not** delete or replace versioned `.geode` files after index submission. The Geode publishing guide recommends GitHub Releases as the download host and warns that replacing an existing package changes its checksum and breaks downloads for that version. The website entry is an index/catalog record; the immutable GitHub release remains the package host.

## Linux note

There is no native Linux Geometry Dash target in the official Geode build action. The Geode Linux developer guide instead describes cross-compiling Windows mods for the Windows game under Wine. GD Next therefore ships Windows x64 and Android 64-bit companion packages only; the separate GD Next desktop application supports Linux x86_64.
