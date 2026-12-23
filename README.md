# WoW Forever EU PvP Alliance — 24/7 Hourly AH Collector

Automatically pulls full hourly auction house snapshots from Blizzard's official
`dynamic-forever-eu` API (ruleset `1` PvP, house `110` Alliance) and stores
compressed `.json.gz` dumps in weekly GitHub Releases (`scans-YYYY-Www`).

Each hour saves two separate assets so tools can sync only what they need:
- `eu-pvp-a_<UTC-timestamp>_comm.json.gz` — commodities / stackables (~1.1 MB)
- `eu-pvp-a_<UTC-timestamp>_gear.json.gz` — gear / non-stackables (~1.75 MB)

## Setup (No `git` CLI required — 4 steps in your browser)

### 1. Create a GitHub repository
Go to https://github.com/new and create a repository (for example `forever-ah-scans`).
- **Public:** unlimited free GitHub Actions minutes and **no GitHub token needed** on your PC to download scans. Your Blizzard API credentials stay strictly private in GitHub Secrets (never visible to anyone).
- **Private:** uses ~720 of your 2,000 free monthly Actions minutes, and requires a read-only fine-grained Personal Access Token in your local `.env` to download scans.

### 2. Upload the files from this folder
Inside your new repo, click **Add file → Upload files** and upload:
- `collect.py`
- `.gitignore`
- `README.md`

Then create the workflow file via **Add file → Create new file**:
- Name it `.github/workflows/hourly_ah_scan.yml`
- Paste the contents of `.github/workflows/hourly_ah_scan.yml` from this folder and commit.
*(GitHub's drag-and-drop uploader often skips hidden dot-folders like `.github`, so creating the workflow file via "Create new file" is the most reliable method.)*

### 3. Add your Blizzard API secrets
Open your repo's **Settings → Secrets and variables → Actions → New repository secret** and add:
- `BLIZZARD_CLIENT_ID` — your Battle.net Client ID
- `BLIZZARD_CLIENT_SECRET` — your Battle.net Client Secret

### 4. Run your first scan
1. Open the **Actions** tab → **Hourly WoW Forever AH Scan** → **Run workflow**.
2. Wait ~20–30 seconds for the green checkmark.
3. Open **Releases** on your repo's right sidebar — you should see `scans-2026-W52` (or current week) containing both `*_comm.json.gz` and `*_gear.json.gz`.

From then on it runs automatically every hour at `:20` past the hour (~6 minutes after Blizzard's `:14` update) and updates `latest.json` once per UTC day so GitHub never pauses the schedule.

## Syncing to your PC
On your PC, set `GITHUB_REPO=your-username/your-repo` (and `GITHUB_TOKEN=...` only if the repo is private) in `scratch/forever-ah-collector/.env`, then double-click `sync_scans.bat`.
