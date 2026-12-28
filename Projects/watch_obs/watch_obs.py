#!/usr/bin/python3
"""watch_obs: warn when an OBS recording or stream stutters, stops or drops, on this Mac and on the MacBook.

https://claude.ai/chat/21d1fde3-7187-3a8f-8dd6-c426148f67fe
https://claude.ai/chat/50295469-e53e-49a3-bee2-b03c501d5366

When the encoder cannot keep up, OBS skips frames: it still writes 30 a second, but most of them are copies of the one
before. OBS counts them as it goes, but only says so in its own window, and in its log after the recording has stopped.

launchd keeps this running (~/Library/LaunchAgents/nl.t0mm1e.watch-obs.plist). Every 10 seconds it asks OBS for that
count, over the WebSocket server of OBS (Tools > WebSocket Server Settings). It also reads the newest OBS log, because
that tells whether a stream dropped or was stopped by hand. It never changes anything in OBS or in its files.
If the settings of that server change during a recording, OBS has to be restarted: its recorder holds on to the port.

If the server does not answer, it looks at the last seconds of the recording itself. That misses part of the stutters,
because a stuttering picture can look just like a quiet screen.

If OBS wants a password, it is read from the settings of the OBS on this Mac. The MacBook has to have the same one.
To reach the MacBook, Python needs permission from macOS (System Settings > Privacy & Security > Local Network).

A window opens when something has to be done now. The rest is a silent notification. Both end up in
~/Library/Logs/watch-obs.log, and so does every stutter, with the name of the recording and the time.

usage:  watch_obs.py            keep watching, as launchd does it
        watch_obs.py --now      what OBS says at this moment, on both Macs
        watch_obs.py --test     show what the window looks like

off:    launchctl bootout gui/$(id -u)/nl.t0mm1e.watch-obs      (until the next login)
on:     launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/nl.t0mm1e.watch-obs.plist
"""
import base64
import hashlib
import json
import os
import re
import select
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

OBS = Path.home() / "Library/Application Support/obs-studio"
STATE = Path.home() / "Library/Caches/nl.t0mm1e.watch-obs.json"
JOURNAL = Path.home() / "Library/Logs/watch-obs.log"
FFMPEG = "/opt/homebrew/bin/ffmpeg"

HERE = "Deze Mac"
OTHERS = {"MacBook": "Subservients-MacBook-Pro.local"}  # other Macs with OBS, and their name on the network
PORT = 4455

ROUND = 10  # seconds between two rounds
SKIPPED = 0.1  # share of skipped frames that is too much: a good recording skips a handful in hours
PATIENCE = 25  # seconds a stutter has to go on before a window opens, so three bad rounds
CLEAR = 60  # seconds without skipped frames before a stutter is over
REPEAT = 600  # seconds before the window about the same stutter opens again
STILL = 60  # seconds a recording may stop growing: even a quiet screen adds 90 kB a second
AWAY = 60  # seconds a stream may be gone before that needs a window
MUTE = 120  # seconds OBS may give no answer
STOPPED = 180  # seconds between stopping a stream on another Mac and starting the next one
SETTLE = 120  # seconds after a reconnect before the recording is called good: a stutter can build up slowly
EVERY = 180  # seconds between two looks at the recording itself, when OBS does not answer

CLUSTER = b"\x1f\x43\xb6\x75"  # where a new group of frames starts in a Matroska file


class WrongPassword(ConnectionError):
    pass


class Link:
    """A connection to the WebSocket server of one OBS. It stays open, because OBS announces every new one."""

    def __init__(self, host, password):
        self.last, self.rest = None, b""
        self.line = self.dial(host)
        key = base64.b64encode(os.urandom(16)).decode()
        hello = ["GET / HTTP/1.1", f"Host: {host}:{PORT}", "Upgrade: websocket", "Connection: Upgrade"]
        hello += [f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13", "", ""]
        self.line.sendall("\r\n".join(hello).encode())
        while b"\r\n\r\n" not in self.rest:
            self.more()
        answer, self.rest = self.rest.split(b"\r\n\r\n", 1)
        if b" 101 " not in answer.split(b"\r\n")[0]:
            raise ConnectionError("dat is geen WebSocket-server")
        login = {"rpcVersion": 1, "eventSubscriptions": 0}
        asked = self.receive().get("authentication")
        if asked:
            mix = lambda text: base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()
            login["authentication"] = mix(mix(password + asked["salt"]) + asked["challenge"])
        self.send(1, login)
        self.receive()

    @staticmethod
    def dial(host):
        trouble = OSError("geen adres")
        for *_, address in socket.getaddrinfo(host, PORT, socket.AF_INET, socket.SOCK_STREAM):
            try:
                return socket.create_connection(address, timeout=3)
            except OSError as error:
                trouble = error
        raise trouble

    def more(self):
        data = self.line.recv(65536)
        if not data:
            raise ConnectionError("OBS verbrak de verbinding")
        self.rest += data

    def take(self, size):
        while len(self.rest) < size:
            self.more()
        data, self.rest = self.rest[:size], self.rest[size:]
        return data

    def hear(self):
        """What OBS says next, or None if that is not a message."""
        kind, size = self.take(2)
        if size > 125:
            size = int.from_bytes(self.take(2 if size == 126 else 8), "big")
        data = self.take(size)
        if kind & 15 == 8:
            if data[:2] == (4009).to_bytes(2, "big"):
                raise WrongPassword("het wachtwoord klopt niet")
            raise ConnectionError("OBS verbrak de verbinding")
        if kind & 15 == 9:  # a ping wants a pong
            self.put(10, data)
        return json.loads(data)["d"] if kind & 15 == 1 else None

    def receive(self):
        while True:
            message = self.hear()
            if message is not None:
                return message

    def put(self, kind, data):
        size = bytes([128 | len(data)]) if len(data) < 126 else bytes([254]) + len(data).to_bytes(2, "big")
        self.line.sendall(bytes([128 | kind]) + size + bytes(4) + data)  # the mask is zeros, so data stays as it is

    def send(self, op, data):
        self.put(1, json.dumps({"op": op, "d": data}).encode())

    def ask(self, what):
        self.send(6, {"requestType": what, "requestId": what})
        answer = self.receive()
        if "responseData" not in answer:
            raise ConnectionError("OBS is nog niet zover")
        return answer["responseData"]

    def look(self, now):
        """What OBS says about itself, with the number of frames, and skipped frames, since the last time."""
        stats, record, stream = self.ask("GetStats"), self.ask("GetRecordStatus"), self.ask("GetStreamStatus")
        total, lost = stats["outputTotalFrames"], stats["outputSkippedFrames"]
        since, was, were = self.last or (now, total, lost)
        if total < was or lost < were:  # OBS counts from 0 again when the first recording or stream starts
            was = were = 0
        self.last = now, total, lost
        seen = dict(since=since, frames=total - was, lost=lost - were, total=total, all_lost=lost)
        seen.update(recording=record["outputActive"], paused=record["outputPaused"])
        seen.update(streaming=stream["outputActive"], reconnecting=stream["outputReconnecting"])
        seen["ran"] = (record if seen["recording"] else stream)["outputDuration"] / 1000
        if not seen["frames"] and seen["ran"] > now - since > 0 and not seen["reconnecting"]:
            seen.update(frames=1, lost=1)  # there should have been hundreds, so the encoder is stuck
        return seen


class Links:
    """The connections to all the OBSes."""

    def __init__(self):
        self.open, self.later, self.why = {}, {}, {}

    def look(self, host, now):
        """What the OBS on a Mac says, or None. The reason for None is in self.why."""
        if now < self.later.get(host, 0):
            return None
        try:
            if host not in self.open:
                self.open[host] = Link(host, password())
            seen, self.why[host] = self.open[host].look(now), None
            return seen
        except (OSError, ValueError, KeyError) as error:
            link, self.why[host] = self.open.pop(host, None), error
            if link:
                link.line.close()
            # not too often: OBS announces every connection and failed login, and a Mac that is asleep keeps us waiting
            self.later[host] = now + (600 if isinstance(error, WrongPassword) else 0 if link and link.last else 30)
            return None

    def wait(self, until):
        """Waits for the next round, but answers a goodbye at once: OBS hangs up to 5 seconds until that is done."""
        while time.time() < until:
            hosts = {link.line: host for host, link in self.open.items()}
            for line in select.select(list(hosts), [], [], max(0, until - time.time()))[0]:
                try:
                    self.open[hosts[line]].hear()
                except (OSError, ValueError, KeyError):
                    self.open.pop(hosts[line]).line.close()


def password():
    try:
        return json.loads((OBS / "plugin_config/obs-websocket/config.json").read_text()).get("server_password", "")
    except (OSError, ValueError):
        return ""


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


def clock(at):
    return time.strftime("%H:%M:%S", time.localtime(at))


# The next three look at one round. They return messages as (key, kind, title, text), and keep track in s.
# A message is given once for every key. The kind is "window", "notification", or "journal" for the log only.


def stutter(now, s, seen, name, words):
    """Skipped frames. name is for the journal, words are the title, the cure and the title of the all-clear."""
    say, began = [], now - seen["ran"]
    ended = s["name"] != name or began > s["until"]
    bad = seen["ran"] >= ROUND and seen["lost"] >= SKIPPED * seen["frames"] > 0 and not (s["from"] and ended)
    if s["from"] and (ended or not bad and now - s["until"] >= CLEAR):
        if s["until"] > s["from"]:
            text = f"{s['name']} haperde van {clock(s['from'])} tot {clock(s['until'])}, "
            text += f"{s['lost'] / s['frames']:.0%} van de beeldjes is overgeslagen"
            say.append((f"over {s['name']} {s['from']}", "journal", text, ""))
        s["from"] = None
    if bad:
        if not s["from"]:
            s.update({"from": max(began, seen["since"]), "name": name, "frames": 0, "lost": 0})
        s.update(until=now, frames=s["frames"] + seen["frames"], lost=s["lost"] + seen["lost"])
        again = began > s["warned"]  # it was stopped and started, and that did not help
        if now - s["from"] >= PATIENCE and (again or now - s["warned"] >= REPEAT):
            s["warned"], s["owe"] = now, True
            text = f"{seen['lost'] / seen['frames']:.0%} van de beeldjes wordt overgeslagen. {words[1]}"
            text += " Komt dit venster daarna terug, start dan OBS opnieuw."
            say.append((f"stutter {name} {now}", "window", words[0], text))
    elif s["owe"] and seen["frames"] and min(now - s["until"], seen["ran"]) >= CLEAR:
        s["owe"] = False
        if now - s["warned"] < 3600:
            say.append((f"good {name} {now}", "notification", words[2], "OBS slaat geen beeldjes meer over."))
    return say


def here(now, obs, alive, s, seen, size, look):
    """This Mac. seen is what OBS says, or None, and size is that of the recording.

    look is a function that gives the share of copied frames in the recording, or None as long as it cannot be used.
    """
    say = []
    if not alive:
        s["mute"] = None
        if obs.recording:
            text = "De opname liep nog. Kijk of OBS is gecrasht."
            say.append((f"gone {obs.recording}", "window", "OBS is weg", text))
        return say
    s["mute"] = None if seen else s["mute"] or now
    if s["mute"] and now - s["mute"] >= MUTE:
        text = "Ik kijk nu naar het beeld zelf, en dat mist een deel van de haperingen. "
        text += "Zet de WebSocket-server aan, of start OBS opnieuw als die al aan staat."
        say.append((f"mute {s['mute']}", "notification", "OBS geeft geen antwoord", text))

    if s["path"] != obs.path:
        s.update(path=obs.path, size=None, grew=now, looked=0, copies=None, suspect=False)
    if not seen and obs.recording and look:
        changed = max(obs.recording, obs.lost or 0, obs.back or 0)
        due = s["looked"] < changed or now - s["looked"] >= (30 if s["suspect"] else EVERY)
        if due and now - changed >= SETTLE:
            s["looked"], s["copies"] = now, look(obs.path)
            if s["copies"] is not None:
                s["suspect"] = s["copies"] >= SKIPPED
                seen = dict(since=now, frames=100, lost=100 * s["copies"], ran=now - obs.recording, paused=False)
    if seen:
        words = ("Je stream hapert", "Stop en start je stream.", "Je stream loopt weer goed")
        if obs.recording:
            words = ("Je OBS-opname hapert", "Stop en start je opname.", "Je opname loopt weer goed")
        say += stutter(now, s, seen, Path(obs.path).name if obs.recording else "De stream", words)

    if not obs.recording or size != s["size"] or seen and seen["paused"]:
        s.update(size=size, grew=now)
    if now - s["grew"] >= STILL:
        text = f"Er komt sinds {clock(s['grew'])} niets meer bij in het bestand. Stop en start je opname."
        say.append((f"still {s['grew']}", "window", "Je OBS-opname staat stil", text))
    if obs.streaming and not obs.recording:
        since = max(obs.streaming, obs.stopped or 0)
        if now - since >= SETTLE:
            text = f"Je streamt wel, maar er loopt geen opname sinds {clock(since)}."
            say.append((f"idle {since}", "window", "OBS neemt niet op", text))

    if obs.gave_up:
        text = f"OBS gaf het om {clock(obs.gave_up)} op."
        say.append((f"gave up {obs.gave_up}", "window", "De stream is gestopt", text))
    elif obs.streaming and obs.lost and not obs.back:
        if now - obs.lost >= AWAY:
            text = f"Sinds {clock(obs.lost)}. OBS probeert het opnieuw."
            say.append((f"lost {obs.lost}", "window", "De stream is weg", text))
    elif obs.streaming and obs.back and SETTLE <= now - obs.back < 900 and not s["from"]:
        mine = "Er loopt geen opname."
        if obs.recording:
            known = seen or s["looked"] >= obs.back and s["copies"] is not None
            mine = "Je opname loopt goed door." if known else "Je opname kon ik niet bekijken."
        text = f"Dat was om {clock(obs.lost)}, en hij loopt weer. {mine}"
        say.append((f"back {obs.lost}", "notification", "De stream was even weg", text))
    return say


def there(now, name, s, seen, why):
    """Another Mac. That one only streams, and its log cannot be read here. why is the reason if OBS says nothing."""
    say, stream = [], f"De stream van de {name}"
    s["mute"] = None if seen else s["mute"] or now
    if not seen:
        if isinstance(why, WrongPassword):
            text = "Het wachtwoord is daar anders dan hier. Zet daar hetzelfde, bij Tools > WebSocket Server Settings."
            say.append((f"{name} locked {s['mute']}", "window", f"OBS op de {name} laat me niet binnen", text))
            s["gone"] = True
        elif s["streaming"] and now - s["mute"] >= MUTE:
            text = f"Sinds {clock(s['mute'])}, en de stream liep nog. "
            off = isinstance(why, ConnectionRefusedError)
            text += "OBS is daar weg, of zijn WebSocket-server staat uit." if off else "Misschien slaapt hij."
            say.append((f"{name} mute {s['mute']}", "window", f"De {name} geeft geen antwoord", text))
            s["gone"] = True
        return say
    if s["gone"]:
        s["gone"] = False
        text = "De stream loopt." if seen["streaming"] else "Er loopt geen stream."
        say.append((f"{name} again {now}", "notification", f"De {name} is er weer", text))

    words = (f"{stream} hapert", "Stop en start hem daar.", f"{stream} loopt weer goed")
    say += stutter(now, s, seen, stream, words)
    if seen["streaming"]:
        s["stopped"] = None
    elif s["streaming"]:
        s["stopped"] = now
    if s["stopped"] and now - s["stopped"] >= STOPPED:
        text = f"Sinds {clock(s['stopped'])}. OBS staat daar nog wel open."
        say.append((f"{name} stopped {s['stopped']}", "window", f"De {name} streamt niet meer", text))
    s["streaming"] = seen["streaming"]

    if seen["reconnecting"]:
        s["away"] = s["away"] or now
        if now - s["away"] >= AWAY:
            text = f"Sinds {clock(s['away'])}. OBS probeert het opnieuw."
            say.append((f"{name} lost {s['away']}", "window", f"{stream} is weg", text))
    elif s["away"]:
        if seen["streaming"]:
            text = f"Dat was om {clock(s['away'])}, en hij loopt weer."
            say.append((f"{name} back {s['away']}", "notification", f"{stream} was even weg", text))
        s["away"] = None
    return say


def fresh():
    """What is remembered about one Mac."""
    s = {"from": None, "until": 0, "name": None, "frames": 0, "lost": 0, "warned": 0, "owe": False, "mute": None}
    s.update(path=None, size=None, grew=0, looked=0, copies=None, suspect=False)
    s.update(streaming=False, stopped=None, away=None, gone=False)
    return s


def write(text):
    with open(JOURNAL, "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H.%M.%S')} {text}\n")


def show(kind, title, text):
    script = "on run {a, b}\ndisplay notification b with title a\nend run"
    if kind == "window":  # because notifications stay out of sight while Do Not Disturb is on
        script = "on run {a, b}\nbeep 2\ndisplay alert a message b as critical giving up after 590\nend run"
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # in a session of its own, because launchd ends whatever a job leaves behind
    subprocess.Popen(["/usr/bin/osascript", "-e", script, title, text], start_new_session=True, **quiet)


def report(name, seen, why):
    """One line about what OBS says now."""
    if not seen:
        return f"{name}: OBS geeft geen antwoord ({why})"
    does = [text for text, on in (("neemt op", seen["recording"]), ("streamt", seen["streaming"])) if on]
    count = f"{seen['all_lost']} van {seen['total']} beeldjes overgeslagen"
    return f"{name}: OBS {' en '.join(does) or 'staat open'}, {count}"


def watch(hosts):
    try:
        old = json.loads(STATE.read_text())
    except (OSError, ValueError):
        old = {}  # the first time, or a file that was cut off
    state = {name: dict(fresh(), **old.get(name, {})) for name in hosts}
    state["told"] = old.get("told", [])
    links, answers, saved, log, before = Links(), {}, None, None, None
    version = Path(__file__).stat().st_mtime

    while Path(__file__).stat().st_mtime == version:  # launchd starts the new one when this file has changed
        now = time.time()
        alive = subprocess.run(["/usr/bin/pgrep", "-xq", "OBS"]).returncode == 0
        newest = max((OBS / "logs").glob("*.txt"), default=None)
        if not newest:  # no OBS on this Mac
            time.sleep(600)
            continue
        if log != (newest, newest.stat().st_size):
            log = newest, newest.stat().st_size
            obs = Session(newest.read_text(errors="replace").splitlines(), newest.name[:10])

        # the speed of writing tells how many bytes to read, so it takes two rounds before there can be a look
        size = Path(obs.path).stat().st_size if alive and obs.recording and Path(obs.path).exists() else None
        rate = (size - before[1]) / (now - before[2]) if size and before and before[0] == obs.path else 0
        before = (obs.path, size, now) if size else None
        look = (lambda path: copied(path, rate)) if rate else None

        seen = {name: links.look(host, now) for name, host in hosts.items() if alive or name != HERE}
        messages = here(now, obs, alive, state[HERE], seen.get(HERE), size, look)
        for name in hosts:
            if name != HERE:
                messages += there(now, name, state[name], seen[name], links.why[hosts[name]])

        for name, answer in seen.items():  # whether OBS answers goes in the journal when that changes
            if answers.get(name) != bool(answer) and (answer or now - state[name]["mute"] >= MUTE):
                answers[name] = bool(answer)
                write(report(name, answer, links.why[hosts[name]]))
        for key, kind, title, text in messages:
            if key not in state["told"]:
                state["told"] = (state["told"] + [key])[-50:]
                write(f"{title}: {text}" if text else title)
                if kind != "journal":
                    show(kind, title, text)
        if saved != json.dumps(state):
            saved = json.dumps(state)
            STATE.write_text(saved)
        links.wait(max(now + ROUND, time.time() + 1))


def main():
    if "--test" in sys.argv:
        return show("window", "Test van watch_obs", "Er is niets aan de hand, je mag me wegklikken.")
    me = socket.gethostname().split(".")[0].lower()
    hosts = {HERE: "127.0.0.1"}
    hosts.update({name: host for name, host in OTHERS.items() if host.split(".")[0].lower() != me})
    if "--now" not in sys.argv:
        return watch(hosts)
    links = Links()
    for name, host in hosts.items():
        print(report(name, links.look(host, time.time()), links.why[host]))


if __name__ == "__main__":
    main()
