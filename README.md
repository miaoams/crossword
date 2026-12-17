# NYT Crosswords

Downloads New York Times crossword puzzles and their solutions as PDFs from the [Seattle Times crossword page](https://nytsyn.pzzl.com/cwd_seattle/), which runs the NYT puzzle 5 weeks after it first appears.

- **Pick your days.** A Monday–Sunday checklist chooses which puzzles to keep, for example Sundays only, or weekdays.
- **Missed days get caught up.** The site keeps the last 7 days online. Each run fetches every puzzle you chose from that week that you don't have yet, so a computer that slept through a run catches up on the next one.
- **Files are named by puzzle date:** `12-13-26-SUN Puzzle.pdf` and `12-13-26-SUN Solution.pdf`. The solution is the "without clues" version.

The PDFs are for personal use. Don't commit them to this repo or share them publicly.

---

## Pick one of three ways to run it

| | Runs when | You need |
|---|---|---|
| **[1. On a server](#1-on-a-server)** | Every day, even if your computer is off | A Google Drive folder (1a), or a Linux machine that's always on (1b) |
| **[2. On your own computer, on a schedule](#2-on-your-own-computer-on-a-schedule)** | Every day, or as soon as your Mac or Linux PC wakes up | [uv](https://docs.astral.sh/uv/) and Chrome |
| **[3. Manually](#3-manually)** | Whenever you run the command | [uv](https://docs.astral.sh/uv/) and Chrome |

Every option starts from your own copy of the code:

```bash
git clone https://github.com/miaoams/crossword.git
cd crossword
```

(For 1a, **fork** the repo on GitHub instead, so the workflow runs in your account.)

Options 2 and 3 use [uv](https://docs.astral.sh/uv/) to manage Python and dependencies. uv reads `pyproject.toml` and the exact versions in `uv.lock`, and downloads a suitable Python (3.10+) if you don't have one:

```bash
brew install uv                                    # macOS
curl -LsSf https://astral.sh/uv/install.sh | sh    # macOS / Linux
```

---

### Choosing days

Every option uses the same day names:

- Interactive checklist (options 2 and 3): `uv run crosswords_download.py --choose-days`

  ```
  Which days' crosswords should be downloaded?
    [ ] Monday
    [ ] Tuesday
    ...
    [x] Sunday
  ```

  Use the arrow keys to move, space to check, `a` for all, `n` for none, and Enter to save. Your choice is saved to `~/.config/nyt-crosswords/config.json` and used by every later run, including scheduled ones, so you can change it without reinstalling anything.
- Command line or servers: `--days mon,sun`, `--days weekdays`, `--days weekend`, `--days all`, or the `NYT_CROSSWORDS_DAYS` environment variable.

If you haven't chosen, it downloads every day.

---

## 1. On a server

### 1a. GitHub Actions + Google Drive (no server of your own)

GitHub runs [`.github/workflows/download-crosswords.yml`](.github/workflows/download-crosswords.yml) once a day and uploads new PDFs to a Google Drive folder.

1. **Make a Google service account.** In [Google Cloud Console](https://console.cloud.google.com/): create a project, enable the **Google Drive API**, then go to **IAM & Admin → Service Accounts → Create**. Open the account, choose **Keys → Add key → JSON**, and download the key file.
2. **Share a Drive folder** with the service account's email address (`…@….iam.gserviceaccount.com`) as **Editor**. The folder ID is the last part of the folder's URL.
3. **In your fork on GitHub**, go to **Settings → Secrets and variables → Actions** and add:
   - Secret `GOOGLE_SERVICE_ACCOUNT_JSON`: paste the whole key file
   - Secret `GOOGLE_FOLDER_ID`: the folder ID
   - Variable `CROSSWORDS_ENABLED`: `true`
   - Variable `CROSSWORD_DAYS` (optional): for example `sun` or `mon,sat,sun`
4. Open the **Actions** tab, enable workflows (GitHub turns them off in forks), then click **Download crosswords → Run workflow** to test it.

> **Note on Google Drive:** Google has been limiting service accounts that write into personal ("My Drive") folders. If uploads fail with `storageQuotaExceeded`, use a **Shared Drive** (needs Google Workspace), or use option 1b or 2 instead.

The PDFs only go to Drive. The workflow never commits them or attaches them as build artifacts, since anyone can see those on a public repo.

To copy one day's puzzles from Drive into iCloud on your Mac, use [`crosswords_sync.py`](#syncing-google-drive--icloud).

### 1b. Any always-on Linux machine (VPS, Raspberry Pi, home server)

**Without Docker** (the same installer as option 2):

```bash
sudo apt install chromium                    # or install Google Chrome
curl -LsSf https://astral.sh/uv/install.sh | sh
uv run crosswords_schedule.py install --days sun --save-dir ~/crosswords
sudo loginctl enable-linger "$USER"          # keep running when you're logged out
```

**With Docker** (Chromium and its driver are bundled and always matched):

```bash
docker build -t nyt-crosswords .
mkdir -p ~/crosswords
docker run --rm --user "$(id -u):$(id -g)" -v ~/crosswords:/app/download nyt-crosswords --days sun
```

To schedule it, add a line to `crontab -e`:

```
30 9 * * * docker run --rm --user 1000:1000 -v /home/you/crosswords:/app/download nyt-crosswords --days sun
```

To also upload to Drive, mount the key read-only and pass the Drive options. Never copy the key into the image.

```bash
docker run --rm -v ~/crosswords:/app/download -v ~/.config/nyt-crosswords/sa.json:/secrets/sa.json:ro \
  nyt-crosswords --google_service_account_file /secrets/sa.json --google_folder_id <folder id>
```

---

## 2. On your own computer, on a schedule

One command sets everything up with [`crosswords_schedule.py`](crosswords_schedule.py):

```bash
uv run crosswords_schedule.py install
```

It will:

1. Run `uv sync` to create `.venv/` with the locked dependencies. Scheduled runs call `.venv/bin/python` directly, so uv doesn't have to be on the scheduler's PATH.
2. Show the Monday–Sunday checklist and ask where to save PDFs.
3. Register a daily job, at 09:00 by default (change it with `--time 07:30`):
   - **macOS:** a launchd agent (`~/Library/LaunchAgents/local.nyt-crosswords.plist`). If the Mac is **asleep** at that time, the job runs as soon as it wakes. If it was **shut down**, the next day's run catches up, because every run backfills 7 days.
   - **Linux:** a systemd user timer with `Persistent=true`, which also catches up after sleep or shutdown. If systemd isn't available, it uses cron plus a catch-up run at boot.

Managing it afterwards:

```bash
uv run crosswords_schedule.py status       # installed? last result? your days
uv run crosswords_schedule.py run-now      # run once right now (good first test)
uv run crosswords_schedule.py logs         # recent output
uv run crosswords_download.py --choose-days   # change days (no reinstall needed)
uv run crosswords_schedule.py uninstall    # remove the schedule
```

Add `--dry-run` to `install` to see exactly what would be written without changing anything. If you move the repo folder, run `install` again.

**Saving to iCloud on a Mac:** pick a folder under `~/Library/Mobile Documents/com~apple~CloudDocs/` when asked. If the log shows `Operation not permitted`, macOS is blocking background access to that folder. Either use a normal folder such as `~/nyt-crosswords`, or give `.venv/bin/python` access under **System Settings → Privacy & Security → Files and Folders / Full Disk Access**.

Windows isn't automated yet. Use option 3 with Task Scheduler, and tick "Run task as soon as possible after a scheduled start is missed".

---

## 3. Manually

```bash
uv run crosswords_download.py --choose-days            # optional: pick your days once
uv run crosswords_download.py --save_dir ~/crosswords  # download
```

`uv run` creates `.venv/` from `uv.lock` the first time and reuses it after that.

Useful options:

| Option | What it does |
|---|---|
| `--save_dir DIR` | Where to save PDFs (default: saved setting, else `./download`) |
| `--days mon,sun` | Override your saved days for this run |
| `--latest-only` | Only the newest puzzle, not the last 7 days |
| `--no-headless` | Show the Chrome window while it works |
| `--google_service_account_file F --google_folder_id ID` | Also upload to Google Drive |
| `--log_level DEBUG` | More detail |

Files you already have are skipped. The script exits with a non-zero code if anything fails, so schedulers and monitoring can spot it.

---

## Syncing Google Drive → iCloud

If Drive is your inbox (option 1a), [`crosswords_sync.py`](crosswords_sync.py) copies chosen days into `<iCloud>/nyt-crosswords/` on your Mac. Configure it with a git-ignored `.env`:

```
ICLOUD_PATH=~/Library/Mobile Documents/com~apple~CloudDocs
GOOGLE_SERVICE_ACCOUNT_FILE=~/.config/nyt-crosswords/service-account.json
GOOGLE_FOLDER_ID=<drive folder id>
```

```bash
uv run crosswords_sync.py --days sun --dry-run
```

## Updating dependencies

```bash
uv lock --upgrade   # move uv.lock to the newest allowed versions
uv sync             # apply to .venv/
```

Commit the updated `uv.lock`. Docker and GitHub Actions install from it with `--frozen`, so every setup runs the same versions.

## Keeping credentials safe

- Keep service-account keys outside the repo, for example in `~/.config/nyt-crosswords/`. The `.gitignore` also blocks common key file names.
- Give each machine or workflow its own key. If you lose access to a machine, delete its key in **Google Cloud Console → IAM & Admin → Service Accounts → Keys**.
- The downloader asks for the `drive.file` scope, which only covers files it creates itself.

## How it works

1. Opens the puzzle picker to see which dates are online (usually 7).
2. For each date that's on one of your days and missing from your folder or Drive, it opens `…/cwd_seattle/#/s/YYMMDD` in headless Chrome and uses the site's **Print** dialog to get the PDF link.
3. Downloads the PDF only from `nytsyn.pzzl.com` over HTTPS, checks that it really is a PDF, and saves it.

If the site is redesigned and the script stops finding things, run with `--no-headless --log_level DEBUG` to watch what happens.

## License

MIT. See [LICENSE](LICENSE).
