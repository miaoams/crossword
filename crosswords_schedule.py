#!/usr/bin/env python3
"""Run the crossword downloader on a schedule on this computer.

Uses only the Python standard library, so you can run it before installing
anything:

    uv run crosswords_schedule.py install      # set everything up
    uv run crosswords_schedule.py status       # is it installed? last run?
    uv run crosswords_schedule.py run-now      # trigger a run immediately
    uv run crosswords_schedule.py logs         # show recent output
    uv run crosswords_schedule.py uninstall    # remove the schedule

What "install" does:
  1. Runs `uv sync` to create .venv/ from uv.lock (uv also fetches a suitable
     Python if needed). Scheduled runs call .venv/bin/python directly, so uv
     doesn't need to be on the scheduler's PATH.
  2. Asks which days to download (Monday-Sunday checklist) and where to save.
  3. Registers a daily job with the OS scheduler:
       macOS  -> launchd agent. If the Mac is asleep at the scheduled time, the
                 job runs as soon as it wakes up.
       Linux  -> systemd user timer with Persistent=true (also catches up after
                 sleep or downtime), or cron plus an @reboot catch-up run if
                 systemd isn't available.
Because each run backfills the last 7 days, a missed day is picked up next run.
"""

import argparse
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import crosswords_config as cfg

NAME = "nyt-crosswords"
LABEL = f"local.{NAME}"
REPO = Path(__file__).resolve().parent
VENV = REPO / ".venv"
VENV_PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
SCRIPT = REPO / "crosswords_download.py"
CRON_MARKER = f"# {NAME}"

SYSTEM = platform.system()
HOME = Path.home()
LAUNCHD_PLIST = HOME / "Library/LaunchAgents" / f"{LABEL}.plist"
MAC_LOG = HOME / "Library/Logs" / f"{NAME}.log"
SYSTEMD_DIR = Path(os.getenv("XDG_CONFIG_HOME", HOME / ".config")) / "systemd/user"
SYSTEMD_SERVICE = SYSTEMD_DIR / f"{NAME}.service"
SYSTEMD_TIMER = SYSTEMD_DIR / f"{NAME}.timer"
CRON_LOG = Path(os.getenv("XDG_STATE_HOME", HOME / ".local/state")) / NAME / "download.log"


def run(cmd, check=True, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, text=True, capture_output=True, **kw)


def say(msg=""):
    print(msg, flush=True)


# --------------------------------------------------------------------------
# Setup steps
# --------------------------------------------------------------------------


def find_uv() -> str:
    uv = shutil.which("uv") or next(
        (str(p) for p in (HOME / ".local/bin/uv", HOME / ".cargo/bin/uv",
                          Path("/opt/homebrew/bin/uv"), Path("/usr/local/bin/uv"))
         if p.exists()),
        None,
    )
    if not uv:
        sys.exit(
            "uv is required: https://docs.astral.sh/uv/getting-started/installation/\n"
            "  macOS:  brew install uv\n"
            "  any OS: curl -LsSf https://astral.sh/uv/install.sh | sh"
        )
    return uv


def ensure_venv() -> None:
    say("Setting up the environment with uv ...")
    subprocess.run([find_uv(), "sync", "--frozen", "--project", str(REPO)], check=True)
    if not VENV_PYTHON.exists():
        sys.exit(f"uv sync finished but {VENV_PYTHON} is missing")


def check_browser() -> None:
    candidates = {
        "Darwin": ["/Applications/Google Chrome.app", str(HOME / "Applications/Google Chrome.app")],
    }.get(SYSTEM, [])
    found = any(Path(p).exists() for p in candidates) or any(
        shutil.which(b) for b in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
    )
    if not found:
        say(
            "Note: Google Chrome wasn't found. Selenium will try to download a copy "
            "on first run; installing Chrome is more reliable."
        )


def default_save_dir() -> str:
    return str(HOME / NAME)


def ask(prompt: str, default: str) -> str:
    if not sys.stdin.isatty():
        return default
    answer = input(f"{prompt} [{default}]: ").strip()
    return answer or default


def collect_settings(args) -> dict:
    config = cfg.load_config()

    if args.days:
        days = cfg.parse_days(args.days)
    elif sys.stdin.isatty():
        days = cfg.choose_days(config.get("days"))
        if days is None:
            sys.exit("Cancelled.")
    else:
        days = config.get("days") or cfg.DAYS

    save_dir = args.save_dir or ask(
        "Folder to save PDFs in", config.get("save_dir") or default_save_dir()
    )
    save_dir = str(Path(save_dir).expanduser().resolve())

    if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", args.time):
        sys.exit("--time must look like 09:00 (24-hour clock)")
    hour, minute = (int(x) for x in args.time.split(":"))

    return {"days": cfg.sort_days(days), "save_dir": save_dir, "hour": hour, "minute": minute}


def job_environment() -> dict:
    env = {"PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"}
    if os.getenv("NYT_CROSSWORDS_CONFIG"):
        env["NYT_CROSSWORDS_CONFIG"] = str(cfg.config_path())
    return env


# --------------------------------------------------------------------------
# macOS: launchd
# --------------------------------------------------------------------------


def mac_domain() -> str:
    return f"gui/{os.getuid()}"


def mac_install(s: dict, dry_run: bool) -> None:
    plist = {
        "Label": LABEL,
        "ProgramArguments": [str(VENV_PYTHON), str(SCRIPT)],
        "WorkingDirectory": str(REPO),
        # launchd runs a missed calendar job once the Mac wakes from sleep
        "StartCalendarInterval": {"Hour": s["hour"], "Minute": s["minute"]},
        "StandardOutPath": str(MAC_LOG),
        "StandardErrorPath": str(MAC_LOG),
        "EnvironmentVariables": job_environment(),
        "ProcessType": "Background",
    }
    if dry_run:
        say(f"Would write {LAUNCHD_PLIST}:\n")
        say(plistlib.dumps(plist).decode())
        return
    LAUNCHD_PLIST.parent.mkdir(parents=True, exist_ok=True)
    MAC_LOG.parent.mkdir(parents=True, exist_ok=True)
    LAUNCHD_PLIST.write_bytes(plistlib.dumps(plist))
    run(["launchctl", "bootout", f"{mac_domain()}/{LABEL}"], check=False)
    run(["launchctl", "bootstrap", mac_domain(), str(LAUNCHD_PLIST)])
    say(f"Installed launchd agent {LAUNCHD_PLIST}")


def mac_uninstall() -> None:
    run(["launchctl", "bootout", f"{mac_domain()}/{LABEL}"], check=False)
    if LAUNCHD_PLIST.exists():
        LAUNCHD_PLIST.unlink()
        say(f"Removed {LAUNCHD_PLIST}")
    else:
        say("No launchd agent was installed.")


def mac_status() -> bool:
    result = run(["launchctl", "print", f"{mac_domain()}/{LABEL}"], check=False)
    if result.returncode != 0:
        return False
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith(("state =", "last exit code =", "runs =")):
            say(f"  {line}")
    return True


def mac_run_now() -> None:
    run(["launchctl", "kickstart", f"{mac_domain()}/{LABEL}"])


# --------------------------------------------------------------------------
# Linux: systemd user timer, else cron
# --------------------------------------------------------------------------


def has_systemd_user() -> bool:
    if not shutil.which("systemctl"):
        return False
    return run(["systemctl", "--user", "show-environment"], check=False).returncode == 0


def systemd_quote(value: str) -> str:
    value = value.replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
    return '"' + value + '"'


def linux_install(s: dict, dry_run: bool) -> None:
    if has_systemd_user():
        env_lines = "".join(
            f"Environment={systemd_quote(f'{k}={v}')}\n"
            for k, v in job_environment().items()
            if k != "PATH"
        )
        service = (
            "[Unit]\nDescription=Download NYT crosswords\n"
            "Wants=network-online.target\nAfter=network-online.target\n\n"
            "[Service]\nType=oneshot\n"
            f"WorkingDirectory={str(REPO).replace('%', '%%')}\n"
            f"{env_lines}"
            f"ExecStart={systemd_quote(str(VENV_PYTHON))} {systemd_quote(str(SCRIPT))}\n"
        )
        timer = (
            "[Unit]\nDescription=Download NYT crosswords daily\n\n"
            "[Timer]\n"
            f"OnCalendar=*-*-* {s['hour']:02d}:{s['minute']:02d}:00\n"
            "Persistent=true\nRandomizedDelaySec=5min\n\n"
            "[Install]\nWantedBy=timers.target\n"
        )
        if dry_run:
            say(f"Would write {SYSTEMD_SERVICE}:\n\n{service}\nand {SYSTEMD_TIMER}:\n\n{timer}")
            return
        SYSTEMD_DIR.mkdir(parents=True, exist_ok=True)
        SYSTEMD_SERVICE.write_text(service)
        SYSTEMD_TIMER.write_text(timer)
        run(["systemctl", "--user", "daemon-reload"])
        run(["systemctl", "--user", "enable", "--now", f"{NAME}.timer"])
        say(f"Installed systemd user timer {SYSTEMD_TIMER}")
        linger = run(
            ["loginctl", "show-user", os.getenv("USER", ""), "-p", "Linger"], check=False
        ).stdout.strip()
        if linger != "Linger=yes":
            say(
                "Tip: on a server, run `sudo loginctl enable-linger $USER` so the timer "
                "keeps running when you're logged out."
            )
        return

    env_prefix = "".join(
        f'{k}="{v}" ' for k, v in job_environment().items() if k != "PATH"
    )
    command = (
        f'cd "{REPO}" && {env_prefix}"{VENV_PYTHON}" "{SCRIPT}" >> "{CRON_LOG}" 2>&1'
    )
    lines = [
        f"{s['minute']} {s['hour']} * * * {command} {CRON_MARKER}",
        # cron skips jobs missed while the machine was off; catch up after boot
        f"@reboot sleep 120 && {command} {CRON_MARKER}",
    ]
    if dry_run:
        say("Would add these crontab lines:\n\n" + "\n".join(lines))
        return
    CRON_LOG.parent.mkdir(parents=True, exist_ok=True)
    crontab_write(crontab_read_without_ours() + lines)
    say("Installed crontab entries (see `crontab -l`).")


def crontab_read_without_ours() -> list:
    current = run(["crontab", "-l"], check=False)
    existing = current.stdout.splitlines() if current.returncode == 0 else []
    return [line for line in existing if not line.rstrip().endswith(CRON_MARKER)]


def crontab_write(lines: list) -> None:
    subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n", text=True, check=True)


def linux_uninstall() -> None:
    removed = False
    if SYSTEMD_TIMER.exists() or SYSTEMD_SERVICE.exists():
        run(["systemctl", "--user", "disable", "--now", f"{NAME}.timer"], check=False)
        for f in (SYSTEMD_TIMER, SYSTEMD_SERVICE):
            if f.exists():
                f.unlink()
        run(["systemctl", "--user", "daemon-reload"], check=False)
        say("Removed systemd user timer.")
        removed = True
    if shutil.which("crontab"):
        current = run(["crontab", "-l"], check=False)
        if current.returncode == 0 and CRON_MARKER in current.stdout:
            crontab_write(crontab_read_without_ours())
            say("Removed crontab entries.")
            removed = True
    if not removed:
        say("No schedule was installed.")


def linux_status() -> bool:
    if SYSTEMD_TIMER.exists():
        out = run(["systemctl", "--user", "list-timers", f"{NAME}.timer", "--all"], check=False)
        say(out.stdout.rstrip())
        return True
    if shutil.which("crontab"):
        current = run(["crontab", "-l"], check=False)
        ours = [l for l in current.stdout.splitlines() if l.rstrip().endswith(CRON_MARKER)]
        for line in ours:
            say(f"  {line}")
        return bool(ours)
    return False


def linux_run_now() -> None:
    if SYSTEMD_TIMER.exists():
        run(["systemctl", "--user", "start", "--no-block", f"{NAME}.service"])
    else:
        subprocess.Popen(
            ["sh", "-c", f'"{VENV_PYTHON}" "{SCRIPT}" >> "{CRON_LOG}" 2>&1'], cwd=REPO
        )


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------


def require_supported() -> None:
    if SYSTEM not in ("Darwin", "Linux"):
        sys.exit(
            f"Scheduling isn't automated on {SYSTEM} yet. Run crosswords_download.py "
            "manually, or create a daily Task Scheduler task that runs it with "
            "'Run task as soon as possible after a scheduled start is missed' ticked."
        )


def cmd_install(args) -> None:
    require_supported()
    settings = collect_settings(args)
    if not args.dry_run:
        ensure_venv()
        check_browser()
        path = cfg.save_config({"days": settings["days"], "save_dir": settings["save_dir"]})
        say(f"Saved settings to {path}")
    (mac_install if SYSTEM == "Darwin" else linux_install)(settings, args.dry_run)
    say()
    say(f"Days:    {cfg.describe_days(settings['days'])}")
    say(f"Save to: {settings['save_dir']}")
    say(f"Runs:    daily at {settings['hour']:02d}:{settings['minute']:02d} "
        "(or as soon as the computer is awake after that)")
    if not args.dry_run:
        say()
        say("Change days any time:  uv run crosswords_download.py --choose-days")
        say("Test it right now:     uv run crosswords_schedule.py run-now && "
            "uv run crosswords_schedule.py logs")


def cmd_uninstall(args) -> None:
    require_supported()
    (mac_uninstall if SYSTEM == "Darwin" else linux_uninstall)()


def cmd_status(args) -> None:
    require_supported()
    installed = (mac_status if SYSTEM == "Darwin" else linux_status)()
    say("Schedule: " + ("installed" if installed else "not installed"))
    config = cfg.load_config()
    if config:
        say(f"Days:     {cfg.describe_days(config.get('days') or cfg.DAYS)}")
        say(f"Save to:  {config.get('save_dir', '(default ./download)')}")


def cmd_run_now(args) -> None:
    require_supported()
    (mac_run_now if SYSTEM == "Darwin" else linux_run_now)()
    say("Started a run in the background. Check progress with: uv run crosswords_schedule.py logs")


def cmd_logs(args) -> None:
    require_supported()
    if SYSTEM == "Linux" and SYSTEMD_TIMER.exists():
        subprocess.run(["journalctl", "--user", "-u", f"{NAME}.service", "-n", str(args.lines), "--no-pager"])
        return
    log = MAC_LOG if SYSTEM == "Darwin" else CRON_LOG
    if not log.exists():
        say(f"No log yet at {log}")
        return
    say("".join(log.read_text(errors="replace").splitlines(keepends=True)[-args.lines:]).rstrip())


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Schedule the NYT crossword downloader on this computer.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Run `install` first; the other commands manage the installed job.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("install", help="Set up the venv, choose days, register the daily job")
    p.add_argument("--time", default="09:00", help="Daily run time, 24-hour HH:MM (default 09:00)")
    p.add_argument("--days", help="Skip the checklist, e.g. 'mon,sun' or 'weekend'")
    p.add_argument("--save-dir", help="Where to save PDFs (skips the prompt)")
    p.add_argument("--dry-run", action="store_true", help="Show what would be installed; change nothing")
    p.set_defaults(func=cmd_install)

    sub.add_parser("uninstall", help="Remove the scheduled job").set_defaults(func=cmd_uninstall)
    sub.add_parser("status", help="Show whether the job is installed").set_defaults(func=cmd_status)
    sub.add_parser("run-now", help="Trigger the scheduled job immediately").set_defaults(func=cmd_run_now)
    p = sub.add_parser("logs", help="Show recent output from scheduled runs")
    p.add_argument("-n", "--lines", type=int, default=40)
    p.set_defaults(func=cmd_logs)

    args = parser.parse_args()
    try:
        args.func(args)
    except subprocess.CalledProcessError as e:
        sys.exit(f"Command failed: {' '.join(map(str, e.cmd))}\n{(e.stderr or '').strip()}")
    except ValueError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
