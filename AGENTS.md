# Project Rules for AI Agents (TaroDisk)

## Internationalization (i18n) — Mandatory

This project supports **8 locales** under `locales/`:
- `zh-tw.json` (source / fallback)
- `zh-hk.json`
- `zh-cn.json`
- `en.json`
- `ja.json`
- `ko.json`
- `es.json`
- `pt-br.json`

Whenever you add or modify any user-facing text:
1. **Never hardcode UI strings** in `.py` files. Always call `t('some.key', ...)` from `i18n.py`.
2. **Keep business logic decoupled from display strings**: use stable internal codes (`'green'`, `'amber'`, `'red'`, `'unused'`, `'all'`, etc.) for dict keys, SQLite queries, and conditionals; only call `t(...)` at the UI/rendering layer.
3. **Update all 8 locale files** in `locales/` in the same change whenever you add, rename, or remove a key. Preserve `{placeholder}` names identically across all locales.
4. **Always run the checker before finishing**:
   ```powershell
   py -3.12 check_i18n.py
   ```
   A task is NOT complete unless `check_i18n.py` exits with code `0`.

## Packaging & Resource Paths

- Never resolve bundled files (`assets/`, `locales/`) directly from `Path(__file__).parent`. Always use `i18n.resource_path(...)` so both `py -3.12 app.py` and PyInstaller builds work identically.
- Store all user data (SQLite databases, `settings.json`, caches) in `%LOCALAPPDATA%\TaroKit\DiskInspector` so installer upgrades never overwrite user data.
- Never change the `AppId` in `installer.iss` so version upgrades cleanly replace previous versions.

## Stored Data Formats

The scan database stores paths compactly (`files_raw`, `folders_raw`, `strings`). The `files` and `folders` views exist only so older read code keeps working, and they rebuild every full path on each read.

- **When you change how data is stored, find every place that writes the same data to disk** (`git grep` for the table, the view, and the column) and change them in the same commit. This covers growth baselines, trend summaries, caches, scan summary sidecars and exports. In v0.3.3 the scan database stopped storing full paths, but growth baselines kept copying them through the `files` view, at 675 MB per baseline, until a review found it.
- **Never build new stored data by reading full paths from the `files` or `folders` view.** Read `files_raw` and `folders_raw` with ids, or store a compact key (see `engine.path_key`).
- **A stored format whose size grows with the number of files needs a size test** that measures bytes per file on a generated scan. Then a format that grows fails the tests before it fills a user's disk. Growth baselines have one (`tests/test_baselines.py`). Add one in the same change whenever you add or change such a format.
- After a change to stored data, measure the real files under `%LOCALAPPDATA%\TaroKit\DiskInspector` against a real scan and report the sizes.

## Versioning

- Stay on the `0.3.x` series (`0.3.0`, `0.3.1`, `0.3.2`, ...) for releases. Never bump the version to `0.4.0` unless explicitly instructed by the user.

## One-Click Update

- **Every release needs a signed `update-<version>.json`.** After downloading the CI-built Setup and before publishing the site, run `py -3.12 tools/sign_release.py <Setup.exe>` on the release PC and attach the JSON to the GitHub release with the other assets. Without it, **Update now** fails and only offers the download page.
- The private key is `~/.tarokit/tarodisk-update-key.pem`. Never print, commit or upload it, and never put it in CI. Never change `PUBLIC_MODULUS` in `selfupdate.py`: installed copies would refuse every later update.
- Do not test the update UI with `PrintWindow` screenshots while it runs; they stall Tk's timers and look like a hang.
