# ps5-payloads

Automated PS5 payload catalog aggregator for [PS5 Payload Manager](https://github.com/itsPLK/ps5-payload-manager).

Every 3 hours (and on configuration changes to `main`), GitHub Actions queries the latest **stable** GitHub releases for the curated repositories in `sources.json`, resolves `.elf` asset URLs and SHA-256 checksums, validates the output schema, and updates `payloads.json`.

## Feed URL

- **Primary (Raw GitHub):**
  ```text
  https://raw.githubusercontent.com/idleadmin/ps5-payloads/main/payloads.json
  ```
- **Optional (GitHub Pages, if enabled):**
  ```text
  https://idleadmin.github.io/ps5-payloads/payloads.json
  ```

## Tracked Repositories (9 Repos, 10 Entries)

| Repository | Catalog ID(s) | Pinned Filename(s) | Notes |
|---|---|---|---|
| [`eymenhuda/elnino-autoloader`](https://github.com/eymenhuda/elnino-autoloader) | `elnino-autoloader` | `elnino-autoloader.elf` | Autoloader installer |
| [`amrly02/elnino-autoloader`](https://github.com/amrly02/elnino-autoloader) | `amrly02-elnino-autoloader` | `amrly02-elnino-autoloader.elf` | Autoloader installer (amrly02 fork) |
| [`HSgod/ViceTuner`](https://github.com/HSgod/ViceTuner) | `vicetuner` | `vicetuner.elf` | Also publishes standalone [`repo.json`](https://raw.githubusercontent.com/HSgod/ViceTuner/main/repo.json) |
| [`Andrew-dll/AniketosHEN_2.0`](https://github.com/Andrew-dll/AniketosHEN_2.0) | `aniketoshen-2` | `aniketoshen-2.elf` | Stable ID/filename across releases |
| [`ItsJokerZz/nexHEN`](https://github.com/ItsJokerZz/nexHEN) | `nexhen-ps5` | `nexhen-ps5.elf` | Filtered to PS5 `.elf` binary only |
| [`Fenix46/kstuff-ng-14.xx`](https://github.com/Fenix46/kstuff-ng-14.xx) | `fenix46-kstuff-ng-14xx` | `kstuff-fenix46-14xx.elf` | Pinned filename avoids `kstuff.elf` collision |
| [`EchoStretch/kstuff-ng`](https://github.com/EchoStretch/kstuff-ng) | `echostretch-kstuff-ng-14xx`, `echostretch-kstuff-ng` | `kstuff-ng-14xx.elf`, `kstuff.elf` | Ordered `assets[]` rules for FW 14.xx and <=13.60 |
| [`Pharaoh2k/kstuff-ng-p2k`](https://github.com/Pharaoh2k/kstuff-ng-p2k) | `pharaoh2k-kstuff-ng-p2k` | `kstuff-ng-p2k.elf` | Normalized from `/releases` URL |
| [`0xFlan/flan-saves`](https://github.com/0xFlan/flan-saves) | `flan-saves` | `flan-saves.elf` | PS5 save manager and USB save installer |

> **Note:** Only **stable** releases (`draft: false`, `prerelease: false` via `/releases/latest`) are included. Repositories that only have prereleases or drafts are skipped with a warning until a stable release is published.

## Payload Sources Reference

- **Upstream Registry:** All tracked repositories, glob filters, and pinned IDs/filenames are defined in [`sources.json`](sources.json).
- **Consumer Format:** The generated [`payloads.json`](payloads.json) follows the [PS5 Payload Manager](https://github.com/itsPLK/ps5-payload-manager) custom **Multiple Payload Sources** catalog schema (`name` + `payloads[]` with `id`, `name`, `filename`, `url`, `version`, `last_update`, `description`, `category`, `author`, and `checksum`).

## PS5 Payload Manager Setup

1. Open **PS5 Payload Manager** on your console.
2. Go to **Settings** (gear icon).
3. Enable **Multiple Payload Sources**.
4. Open **Manage Sources** -> **+ Add Source**.
5. Paste the feed URL:
   `https://raw.githubusercontent.com/idleadmin/ps5-payloads/main/payloads.json`
6. Select **Add** and refresh your payload list.

## Adding or Removing Sources

1. Edit `sources.json` to add, update, or remove an entry under `sources[]`.
   - Use `include` / `exclude` (case-insensitive globs) for single-binary repos, or ordered `assets[]` rules for multi-binary repos.
   - Pin a unique `id` (`^[a-z0-9._-]+$`) and unique local `filename` ending in `.elf`.
2. Run local checks (Python 3.12 stdlib only, no `pip install` needed):
   ```bash
   python3 -m unittest discover -s tests -v
   python3 scripts/update_payloads.py
   python3 scripts/validate_payloads.py
   ```
3. Commit and push to `main`. GitHub Actions will automatically run tests, refresh `payloads.json`, and validate the catalog.
