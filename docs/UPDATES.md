# Automatic updates

GD Next checks the latest stable GitHub Release from `D1spell-tech/gd-next`. It performs the check in the background at startup no more than once every 24 hours. Users can trigger a check manually from **Settings → Software updates**.

## Update verification

The updater reads the release tag and the platform-specific asset from the public GitHub Releases API. It only accepts release assets from this repository and requires a SHA-256 digest in the release asset metadata. It checks the downloaded byte count and SHA-256 value before saving the package under the app's local data directory.

Only stable releases are checked. Drafts and prereleases are not offered by the GitHub latest-release endpoint.

## Installation behavior

- **Windows x86_64:** downloads `GD-Next-Setup-<version>.exe` and launches Inno Setup silently. The installer uses the existing per-user install location and closes the running app before replacing files. It does not need administrator rights.
- **Debian / Ubuntu amd64:** downloads `GD-Next_<version>_amd64.deb` and launches `pkexec apt install -y <package>`. The operating system asks the user to authorize package installation.
- **Portable Linux:** automatic package installation is intentionally disabled to avoid creating a second system-wide copy instead of replacing the portable folder. The updater displays a clear message; download the latest `GD-Next-<version>-linux-x86_64.tar.gz` archive from GitHub Releases and replace the extracted folder manually.

The updater does not run elevated code downloaded from an arbitrary host. It uses fixed GitHub repository URLs, validates the expected asset name, enforces a 100 MiB size ceiling, and verifies the published SHA-256 digest before starting the platform installer.

## Release requirements

Every desktop release must attach the matching Windows setup and Debian/Ubuntu `.deb` assets. GitHub's Release API must expose an asset `digest` value with the `sha256:` prefix. The current desktop build matrix and release workflow already publish these platform packages; keep that naming convention when changing the packaging workflow. Keep the versions in `pyproject.toml` and `desktop/Cargo.toml` identical: the updater compares the latest tag against the native GUI's Cargo package version. A Python test enforces this release invariant.

The feature is first available in the next tagged desktop release after its merge. Existing older installations do not contain the updater and must install that release once manually; subsequent releases can be installed from within the app.
