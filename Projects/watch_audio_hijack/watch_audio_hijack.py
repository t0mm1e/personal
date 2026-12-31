#!/usr/bin/python3
"""watch_audio_hijack: warn when Audio Hijack stops recording, or records nothing but silence.

https://claude.ai/chat/e4b361b0-6445-3a4d-b3d3-0e0d6836cb92
https://claude.ai/chat/b49febce-ee83-3a23-92b2-a3ff1d2608a4

After a restart of the Mac, Audio Hijack opens by itself, but its session only runs if Auto Run is on. An app that is
open looks fine, so a stopped session can go unnoticed for hours.

launchd starts this every minute (~/Library/LaunchAgents/nl.t0mm1e.watch-audio-hijack.plist). It asks lsof which
recordings Audio Hijack has open and how big they are, because macOS keeps launchd out of iCloud Drive, where the
recordings are. The size tells enough: ALAC squeezes silence to almost nothing, so a recording that hardly grows has
no signal. Every open recording counts: when one reaches 2 GB, Audio Hijack goes on in a new file and keeps the full
one open for minutes. It never touches Audio Hijack or its files.

The popup is the red window of ~/Projects/red_window, in the top right corner. It is not a notification, because those
stay out of sight while Do Not Disturb is on. It goes away by itself when the recording is fine again.
What it said is in ~/Library/Logs/watch-audio-hijack.log.

usage:  watch_audio_hijack.py            one round, as launchd does it
        watch_audio_hijack.py --test     show what the popup looks like

off:    launchctl bootout gui/$(id -u)/nl.t0mm1e.watch-audio-hijack      (until the next login)
on:     launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/nl.t0mm1e.watch-audio-hijack.plist
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "red_window"))
import red_window  # the window itself, shared with move_mic_pro

LABEL = "nl.t0mm1e.watch-audio-hijack"
TAG = f"{LABEL}.popup"  # by this red_window knows which window is ours
SESSION = "LISTEN4EVER"
STATE = Path.home() / f"Library/Caches/{LABEL}.json"
JOURNAL = Path.home() / "Library/Logs/watch-audio-hijack.log"

PATIENCE = 110  # seconds something may be wrong before the popup opens: a restart takes a moment
REPEAT = 1800  # seconds before a popup that was clicked away comes back
SILENT = 30_000  # bytes per second: the quietest minute of nine nights was 52,600, digital silence is about 600


def recording():
    """The recordings Audio Hijack has open: (is it open, {path: size}). The dict is empty if it records nothing."""
    pid = subprocess.run(["/usr/bin/pgrep", "-x", "Audio Hijack"], stdout=subprocess.PIPE).stdout.decode().split()
    if not pid:
        return False, {}
    # -b: do not wait for network drives that are gone
    command = ["/usr/sbin/lsof", "-b", "-w", "-p", ",".join(pid), "-Fsn"]
    out = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30).stdout.decode()
    if not out:
        raise RuntimeError("lsof said nothing")
    files = re.findall(r"^s(\d+)\nn(/.*\.(?:mp4|m4a|aiff|wav|caf|flac|mp3))$", out, re.M)
    return True, {path: int(size) for size, path in files}


def trouble(now, alive, growing, rate, written):
    """What is wrong at this moment, as (kind, title, text), or None. written is when a recording last grew."""
    last = ""
    if written:
        then = time.localtime(written)
        today = then[:3] == time.localtime(now)[:3]
        last = f"De laatste opname stopte {time.strftime('om %H:%M' if today else 'op %d-%m om %H:%M', then)}. "
    if not alive:
        return "closed", "Audio Hijack staat uit", f"{last}Open hem en zet {SESSION} aan."
    if not growing:
        return "idle", "Audio Hijack neemt niet op", f"{last}Klik op Run bij {SESSION}."
    if rate is not None and rate < SILENT:
        text = "Er wordt opgenomen, maar er komt geen geluid binnen. Staat de QuadCast op mute?"
        return "silent", "Audio Hijack hoort niets", text
    return None


def look(now, seen, state):
    """Compares what is open now with the round before. Keeps track in state, and returns what is wrong, or None."""
    alive, files = seen
    before = state["files"]
    # not just the biggest one: a recording that is full stays open for minutes, next to the one that grows
    new = any(path not in before for path in files)
    grown = sum(max(size - before[path], 0) for path, size in files.items() if path in before)
    growing = new or grown > 0
    rate = grown / (now - state["at"]) if grown and not new and now > state["at"] else None
    if growing:
        state["written"] = now
    state.update(files=files, at=now)
    return trouble(now, alive, growing, rate, state["written"])


def judge(now, found, state, is_open):
    """What to do in this round: "show", "hide" or None. Keeps track in state."""
    if not found:
        done = "hide" if state["shown"] else None
        state.update(kind=None, since=0, shown=0)
        return done
    if state["kind"] != found[0]:
        state.update(kind=found[0], since=state["since"] or now, shown=0)
    if now - state["since"] >= PATIENCE and now - state["shown"] >= REPEAT and (not is_open or not state["shown"]):
        state["shown"] = now
        return "show"
    return None


def write(text):
    with open(JOURNAL, "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H.%M.%S')} {text}\n")


def main():
    if "--test" in sys.argv:
        return red_window.show("Test van watch_audio_hijack", "Er is niets aan de hand, je mag me wegklikken.", TAG)
    state = {"files": {}, "at": 0, "written": None, "kind": None, "since": 0, "shown": 0}
    try:
        kept = json.loads(STATE.read_text())
        state.update({key: kept[key] for key in state if key in kept})  # an older version kept other things
    except (OSError, ValueError):
        pass  # the first round, or a file that was cut off
    try:
        seen = recording()
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        return write(f"kon niet kijken: {error}")
    now = time.time()
    found = look(now, seen, state)
    action = judge(now, found, state, red_window.is_open(TAG))
    if action == "show":
        write(f"{found[1]}: {found[2]}")
        red_window.show(*found[1:], TAG)
    elif action == "hide":
        write("Audio Hijack neemt weer op.")
        red_window.hide(TAG)
    STATE.write_text(json.dumps(state))


if __name__ == "__main__":
    main()
