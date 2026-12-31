# Submitting GD Next Telemetry to the Geode Index

**Status: ready for submission; not yet listed.**

## Direct package URL to paste into Geode

For the maintainer's Windows installation (Geometry Dash **2.2091**, Geode **6.2.0**), use this exact direct download URL:

\`\`\`text
https://github.com/D1spell-tech/gd-next/releases/download/gdnext-telemetry-v0.1.2/gdnext-telemetry-win-gd2091.geode
\`\`\`

This is the actual \`.geode\` asset in the published v0.1.2 GitHub release. Do not paste the repository URL or the release-page URL into Geode; the submission form needs the direct file URL above.

## Source and release

- Mod ID: \`d1spell.gdnext-telemetry\`
- Display name: \`GD Next Telemetry\`
- Source code: https://github.com/D1spell-tech/gd-next/tree/main/geode-companion
- Published package release: https://github.com/D1spell-tech/gd-next/releases/tag/gdnext-telemetry-v0.1.2
- Geode manifest: https://github.com/D1spell-tech/gd-next/blob/main/geode-companion/mod.json

## Direct download links

| Geometry Dash | Geode SDK | OS | Direct \`.geode\` file |
|---|---|---|---|
| 2.2081 | 5.11.2 | Windows x64 | [Download](https://github.com/D1spell-tech/gd-next/releases/download/gdnext-telemetry-v0.1.2/gdnext-telemetry-win-gd2081.geode) |
| 2.2081 | 5.11.2 | Android 64-bit | [Download](https://github.com/D1spell-tech/gd-next/releases/download/gdnext-telemetry-v0.1.2/gdnext-telemetry-android64-gd2081.geode) |
| 2.2091 | 6.2.0 | Windows x64 | [Download](https://github.com/D1spell-tech/gd-next/releases/download/gdnext-telemetry-v0.1.2/gdnext-telemetry-win-gd2091.geode) |
| 2.2091 | 6.2.0 | Android 64-bit | [Download](https://github.com/D1spell-tech/gd-next/releases/download/gdnext-telemetry-v0.1.2/gdnext-telemetry-android64-gd2091.geode) |

## Submit through the Geode website

The official [Geode publishing guide](https://github.com/geode-sdk/docs/blob/main/mods/publishing.md) currently describes this flow:

1. Open [geode-sdk.org](https://geode-sdk.org/) and sign in using the **Login** link.
2. Open your user page from the username menu.
3. Find **Submit a new mod** on your user page.
4. Paste the direct \`.geode\` URL from the first section, and provide the source repository:
   \`https://github.com/D1spell-tech/gd-next/tree/main/geode-companion\`.
5. Complete the form's validation prompts and wait for an index administrator to approve the submission.

All submitted mods must provide source code. The Geode Index does not mirror source files from a bare binary package; the public companion source above is therefore included.

## Releasing updates

Publish each update as a new immutable GitHub release with a higher mod version, then use the mod's **Modify** tab on the Geode website to submit the new direct package URL. Do not replace an existing release or uploaded \`.geode\` file: its checksum would change and existing downloads of that version would break.

## Linux note

There is no native Linux Geometry Dash target in the official Geode build action. The Geode Linux developer guide describes cross-compiling Windows mods for the Windows game running under Wine. GD Next therefore builds the Geode companion for Windows x64 and Android 64-bit; the separate GD Next desktop application supports Linux x86_64.
