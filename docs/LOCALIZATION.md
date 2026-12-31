# Localization

GD Next loads JSON translation dictionaries into its native Rust desktop application. English is the source language and Russian is the initial complete translation.

## Languages

The desktop language selector includes:

- English (`en`) — source language.
- Russian (`ru`) — primary translation.
- Spanish (`es`), French (`fr`), German (`de`), Japanese (`ja`), Korean (`ko`), and Polish (`pl`) — additional Crowdin targets.

The additional locale files start as empty JSON objects. Until translations are added in Crowdin, reviewed, and merged, missing strings fall back to English. The selected locale is stored locally in `ui-settings.json`.

## Connect Crowdin

1. Create a Crowdin project for GD Next and set English as the source language.
2. Add Russian, Spanish, French, German, Japanese, Korean, and Polish as target languages.
3. In the GitHub repository, open **Settings → Secrets and variables → Actions** and add:
   - `CROWDIN_PROJECT_ID` — the numeric ID shown in Crowdin project API tools.
   - `CROWDIN_PERSONAL_TOKEN` — a Crowdin personal access token with permission to manage the project.
4. Start **Actions → Crowdin localization → Run workflow**, or update `desktop/i18n/en.json` on `main`.

The workflow uploads the English source and the existing translations, downloads approved translations, and opens a pull request against `main`. Review the generated locale files before merging. When the two Crowdin secrets are absent, the workflow reports a notice and skips synchronization; it does not fail ordinary CI.

The integration uses the official [Crowdin GitHub Action](https://github.com/crowdin/github-action) and the root `crowdin.yml` configuration. Refer to [Crowdin's configuration-file documentation](https://support.crowdin.com/developer/configuration-file/) for available options.

## Add or change interface text

1. Add the English source string as both the key and value in `desktop/i18n/en.json`.
2. Add the Russian translation under the same key in `desktop/i18n/ru.json`.
3. Use `tr(&self.language, "English source string")` for a simple label, or `tr_format` for a string containing positional `{}` placeholders.
4. Keep placeholders unchanged between languages. Do not put personal data, save-file contents, or secrets in translation strings.
5. Run `python -m pytest -q`. Localization tests check JSON validity, matching English/Russian keys, and every translation key referenced from Rust.

Never commit Crowdin credentials. Store them only in GitHub Actions secrets.

## Current status

The runtime recognizes all eight locale codes. English and Russian are populated. Spanish, French, German, Japanese, Korean, and Polish are placeholders until their Crowdin translations are exported and merged. The UI displays the English source text for missing translations.

Adding another language requires updating the locale selector, the runtime dictionary loader, and the matching `desktop/i18n/<code>.json` file.
