#!/usr/bin/python3
"""watch_obs: warn when the OBS recording freezes, or when the stream drops.

https://claude.ai/chat/21d1fde3-7187-3a8f-8dd6-c426148f67fe

When the encoder cannot keep up, OBS still writes 30 frames a second, but most of them are copies of the one
before. OBS only mentions that in its log after the recording has stopped, so this looks at the recording itself.

launchd starts it every 30 seconds (~/Library/LaunchAgents/nl.t0mm1e.watch-obs.plist). It reads the newest OBS
log, and every few minutes the last seconds of the recording. It never touches OBS or its files.

A window opens only when something has to be done: the recording freezes or is not running, or the stream stays
away. A stream that comes back by itself is a silent notification. Both end up in ~/Library/Logs/watch-obs.log.

usage:  watch_obs.py            one round, as launchd does it
        watch_obs.py --test     show what the window looks like

off:    launchctl bootout gui/$(id -u)/nl.t0mm1e.watch-obs      (until the next login)
on:     launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/nl.t0mm1e.watch-obs.plist
"""
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

LOGS = Path.home() / "Library/Application Support/obs-studio/logs"
STATE = Path.home() / "Library/Caches/nl.t0mm1e.watch-obs.json"
JOURNAL = Path.home() / "Library/Logs/watch-obs.log"
FFMPEG = "/opt/homebrew/bin/ffmpeg"

SETTLE = 120  # seconds after a start or a reconnect before the recording is judged: freezing builds up slowly
EVERY = 180  # seconds between two looks at the recording
REPEAT = 600  # seconds before the warning about a frozen recording is given again
AWAY = 60  # seconds the stream may be gone before that needs a window
FROZEN = 0.1  # share of copied frames: good recordings stay below 0.06, frozen ones climb to 0.8 in a few minutes

CLUSTER = b"\x1f\x43\xb6\x75"  # where a new group of frames starts in a Matroska file


class Session:
    """What an OBS log says about the stream and the recording. All times are seconds since 1970, or None."""

    def __init__(self, lines, date):
        self.streaming = self.lost = self.back = self.gave_up = None
        self.recording = self.stopped = self.path = None
        day, last = datetime.strptime(date, "%Y-%m-%d"), None
        for line in lines:
            m = re.match(r"(\d\d):(\d\d):(\d\d)\.\d+: (.*)", line)
            if not m:
                continue
            at = day + timedelta(hours=int(m[1]), minutes=int(m[2]), seconds=int(m[3]))
            if last and at < last - timedelta(hours=12):  # past midnight
                day, at = day + timedelta(days=1), at + timedelta(days=1)
            last = at
            self.read(at.timestamp(), m[4])

    def read(self, at, text):
        if "Streaming Start" in text:
            self.streaming, self.lost, self.back, self.gave_up = at, None, None, None
        elif "User stopped the stream" in text:
            self.streaming = None
        elif "Streaming Stop" in text and self.streaming:
            self.streaming, self.gave_up = None, at
        elif "'adv_stream'] Disconnected from" in text:
            self.lost, self.back = at, None
        elif "'adv_stream'] Connection to" in text and text.endswith("successful") and self.lost and not self.back:
            self.back = at
        elif "] Writing file '" in text:
            self.recording, self.path = at, text.split("'")[-2]
        elif "] Output of file '" in text:
            self.recording, self.stopped = None, at


def copied(path, rate):
    """Share of the last frames that are copies of the frame before them, or None if that cannot be told."""
    with open(path, "rb") as f:
        head = f.read(1 << 20)
        size = f.seek(0, 2)
        f.seek(max(0, size - int(min(80e6, max(2e6, rate * 25)))))  # about 25 seconds, so with a keyframe in it
        tail = f.read()
    if CLUSTER not in head or CLUSTER not in tail:
        return None
    video = head[: head.index(CLUSTER)] + tail[tail.index(CLUSTER) :]
    look = "select='st(0,max(ld(0),key))',signalstats,metadata=print:key=lavfi.signalstats.YDIF:file=-"
    command = [FFMPEG, "-nostdin", "-v", "quiet", "-f", "matroska", "-i", "pipe:0", "-map", "0:v:0"]
    command += ["-vf", look, "-frames:v", "150", "-f", "null", "-"]
    try:
        out = subprocess.run(command, input=video, stdout=subprocess.PIPE, timeout=90).stdout.decode()
    except subprocess.TimeoutExpired:
        return None
    change = [float(x) for x in re.findall(r"YDIF=(\S+)", out)][1:]  # average change per pixel since the last frame
    return sum(x < 0.002 for x in change) / len(change) if len(change) >= 60 else None


def judge(now, obs, alive, state, look):
    """One round: returns messages as (key, urgent, title, text), and keeps track in state.

    look is a function that gives the share of copied frames, or None as long as looking is not possible.
    """
    clock = lambda at: time.strftime("%H:%M:%S", time.localtime(at))
    say = []
    if not alive:
        if obs.recording:
            say.append((f"gone {obs.recording}", True, "OBS is weg", "De opname liep nog. Kijk of OBS is gecrasht."))
        return say

    if state.get("path") != obs.path:
        state.update(path=obs.path, looked=0, copies=None, suspect=0, warned=0)
    if obs.recording and look:
        changed = max(obs.recording, obs.lost or 0, obs.back or 0)
        due = state["looked"] < changed or state["suspect"] == 1 or now - state["looked"] >= EVERY
        if due and now - changed >= SETTLE:
            state["looked"], state["copies"] = now, look(obs.path)
            state["suspect"] = state["suspect"] + 1 if (state["copies"] or 0) >= FROZEN else 0
        if state["suspect"] >= 2 and now - state["warned"] >= REPEAT:
            state["warned"] = state["frozen"] = now
            text = f"{state['copies']:.0%} van de laatste beeldjes is een herhaling. Stop en start je opname."
            text += " Komt dit venster daarna terug, start dan OBS opnieuw."
            say.append((f"frozen {now}", True, "Je OBS-opname bevriest", text))
        elif state["frozen"] and state["copies"] is not None and not state["suspect"]:
            if now - state["frozen"] < 3600:
                say.append((f"good {now}", False, "Je opname loopt weer goed", "Er zitten geen herhalingen meer in."))
            state["frozen"] = 0
    elif obs.streaming and not obs.recording:
        since = max(obs.streaming, obs.stopped or 0)
        if now - since >= SETTLE:
            text = f"Je streamt wel, maar er loopt geen opname sinds {clock(since)}."
            say.append((f"idle {since}", True, "OBS neemt niet op", text))

    if obs.gave_up:
        say.append((f"gave up {obs.gave_up}", True, "De stream is gestopt", f"OBS gaf het om {clock(obs.gave_up)} op."))
    elif obs.streaming and obs.lost and not obs.back:
        if now - obs.lost >= AWAY:
            text = f"Sinds {clock(obs.lost)}. OBS probeert het opnieuw."
            say.append((f"lost {obs.lost}", True, "De stream is weg", text))
    elif obs.streaming and obs.back and now - obs.back < 900 and not state["suspect"]:
        if obs.recording and state["looked"] < obs.back:
            return say  # first see what it did to the recording
        mine = "Er loopt geen opname."
        if obs.recording:
            mine = "Je opname kon ik niet bekijken." if state["copies"] is None else "Je opname loopt goed door."
        text = f"Dat was om {clock(obs.lost)}, en hij loopt weer. {mine}"
        say.append((f"back {obs.lost}", False, "De stream was even weg", text))
    return say


def write(text):
    with open(JOURNAL, "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H.%M.%S')} {text}\n")


def show(urgent, title, text):
    if urgent:  # a window, because notifications stay out of sight while Do Not Disturb is on
        script = "on run {a, b}\nbeep 2\ndisplay alert a message b as critical giving up after 590\nend run"
        quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # in a session of its own, because launchd ends whatever a job leaves behind
        subprocess.Popen(["/usr/bin/osascript", "-e", script, title, text], start_new_session=True, **quiet)
    else:
        script = "on run {a, b}\ndisplay notification b with title a\nend run"
        subprocess.run(["/usr/bin/osascript", "-e", script, title, text])


def main():
    if "--test" in sys.argv:
        return show(True, "Test van watch_obs", "Er is niets aan de hand, je mag me wegklikken.")
    state = {"path": None, "looked": 0, "copies": None, "suspect": 0, "warned": 0, "frozen": 0}
    try:
        state.update(json.loads(STATE.read_text()))
    except (OSError, ValueError):
        pass  # the first round, or a file that was cut off
    now, log = time.time(), max(LOGS.glob("*.txt"), key=lambda p: p.name)
    obs = Session(log.read_text(errors="replace").splitlines(), log.name[:10])
    alive = subprocess.run(["/usr/bin/pgrep", "-xq", "OBS"]).returncode == 0

    # the speed of writing tells how many bytes to read, so it takes two rounds before there can be a look
    path, seen, before = state.get("size") or (None, 0, 0)
    size = Path(obs.path).stat().st_size if alive and obs.recording and Path(obs.path).exists() else None
    grown = size - before if size is not None and path == obs.path else None

    def look(path):
        if not grown:
            return 1.0  # nothing was written at all
        share = copied(path, grown / (now - seen))
        if share is None:
            write(f"kan de laatste beeldjes niet lezen: {Path(path).name}")
        elif state.get("first") != path:
            state["first"] = path
            write(f"eerste blik op {Path(path).name}: {share:.0%} herhaald")
        return share

    messages = judge(now, obs, alive, state, look if grown is not None else None)
    state["size"] = [obs.path, now, size] if size is not None else None
    told = state.setdefault("told", [])
    for key, urgent, title, text in messages:
        if key not in told:
            told.append(key)
            write(f"{title}: {text}")
            show(urgent, title, text)
    state["told"] = told[-50:]
    STATE.write_text(json.dumps(state))


if __name__ == "__main__":
    main()
