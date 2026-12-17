"""Shared settings: which days to download, where to save, Drive details.

Settings live in ~/.config/nyt-crosswords/config.json (override the location
with NYT_CROSSWORDS_CONFIG). Both the downloader and the scheduler read it, so
you can change your days later without reinstalling the schedule:

    python3 crosswords_download.py --choose-days
"""

import json
import os
import sys
from pathlib import Path
from typing import Iterable, List, Optional

DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
DAY_NAMES = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]

_ALIASES = {
    "all": DAYS,
    "daily": DAYS,
    "weekdays": DAYS[:5],
    "weekend": DAYS[5:],
    "weekends": DAYS[5:],
}


def config_path() -> Path:
    return Path(
        os.getenv("NYT_CROSSWORDS_CONFIG", "~/.config/nyt-crosswords/config.json")
    ).expanduser()


def load_config() -> dict:
    path = config_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError) as e:
        print(f"Warning: ignoring unreadable config {path}: {e}", file=sys.stderr)
        return {}


def save_config(updates: dict) -> Path:
    path = config_path()
    config = load_config()
    config.update(updates)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2) + "\n")
    return path


def parse_days(text: str) -> List[str]:
    """Parse "mon,wed,sun", "Monday Sunday", "weekdays", "weekend" or "all"."""
    selected = set()
    for token in text.replace(",", " ").split():
        token = token.strip().lower()
        if token in _ALIASES:
            selected.update(_ALIASES[token])
            continue
        match = [d for d, name in zip(DAYS, DAY_NAMES) if name.lower().startswith(token)]
        if len(token) < 2 or len(match) != 1:
            raise ValueError(
                f"Unknown day {token!r}. Use names like mon,tue,...,sun, "
                "'weekdays', 'weekend' or 'all'."
            )
        selected.update(match)
    if not selected:
        raise ValueError("No days selected.")
    return sort_days(selected)


def sort_days(days: Iterable[str]) -> List[str]:
    return [d for d in DAYS if d in set(days)]


def describe_days(days: Iterable[str]) -> str:
    days = sort_days(days)
    if days == DAYS:
        return "every day"
    return ", ".join(DAY_NAMES[DAYS.index(d)] for d in days)


def choose_days(initial: Optional[Iterable[str]] = None) -> Optional[List[str]]:
    """Show a Monday-Sunday checklist. Returns the chosen days, or None if cancelled."""
    checked = [d in set(initial or DAYS) for d in DAYS]
    if sys.stdin.isatty() and sys.stdout.isatty() and os.getenv("TERM", "dumb") != "dumb":
        try:
            import curses

            return curses.wrapper(_curses_checklist, checked)
        except Exception:
            pass  # fall back to the plain-text checklist below
    return _text_checklist(checked)


def _curses_checklist(stdscr, checked: List[bool]) -> Optional[List[str]]:
    import curses

    curses.curs_set(0)
    pos, message = 0, ""
    while True:
        stdscr.erase()
        stdscr.addstr(0, 0, "Which days' crosswords should be downloaded?")
        stdscr.addstr(1, 0, "Up/down: move   space: check/uncheck   a: all   n: none")
        stdscr.addstr(2, 0, "Enter: save     q: cancel")
        for i, name in enumerate(DAY_NAMES):
            box = "[x]" if checked[i] else "[ ]"
            attr = curses.A_REVERSE if i == pos else curses.A_NORMAL
            stdscr.addstr(4 + i, 2, f"{box} {name}", attr)
        if message:
            stdscr.addstr(12, 0, message)
        stdscr.refresh()

        key = stdscr.getch()
        message = ""
        if key in (curses.KEY_UP, ord("k")):
            pos = (pos - 1) % 7
        elif key in (curses.KEY_DOWN, ord("j")):
            pos = (pos + 1) % 7
        elif key == ord(" "):
            checked[pos] = not checked[pos]
        elif key == ord("a"):
            checked[:] = [True] * 7
        elif key == ord("n"):
            checked[:] = [False] * 7
        elif key in (curses.KEY_ENTER, 10, 13):
            if any(checked):
                return [d for d, c in zip(DAYS, checked) if c]
            message = "Pick at least one day."
        elif key == ord("q"):
            return None


def _text_checklist(checked: List[bool]) -> Optional[List[str]]:
    while True:
        print("\nWhich days' crosswords should be downloaded?")
        for i, name in enumerate(DAY_NAMES, 1):
            print(f"  {i}. [{'x' if checked[i - 1] else ' '}] {name}")
        try:
            answer = input(
                "Type numbers to check/uncheck (e.g. '1 7'), 'a' for all, "
                "'n' for none, Enter to save, 'q' to cancel: "
            ).strip().lower()
        except EOFError:
            return None
        if answer == "":
            if any(checked):
                return [d for d, c in zip(DAYS, checked) if c]
            print("Pick at least one day.")
        elif answer == "q":
            return None
        elif answer == "a":
            checked[:] = [True] * 7
        elif answer == "n":
            checked[:] = [False] * 7
        else:
            for token in answer.replace(",", " ").split():
                if token.isdigit() and 1 <= int(token) <= 7:
                    checked[int(token) - 1] = not checked[int(token) - 1]
                else:
                    print(f"Ignoring {token!r}: use numbers 1-7.")
