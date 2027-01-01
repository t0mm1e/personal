#!/usr/bin/python3
"""transcribe_mic_pro: let MacWhisper transcribe the MIC PRO recordings at night, to lay next to the Plaud transcripts.

https://claude.ai/chat/c6d977be-f643-3ab3-aa30-d26e8ef168a5

https://claude.ai/chat/7de6cb58-508a-3a7d-bfad-8ef4f34919ce

A MIC PRO cuts a recording into blocks of half an hour, and move_mic_pro puts those on GREENSTORAGE. This takes the
blocks that have no transcript yet, newest recording first, and puts blocks that follow each other in one file, in the
day folder of the Plaud transcripts and with the same layout:

    2026-12-22 16.12.16 - MIC PRO - macwhisper.md

Every block also gets into the app, as a small copy to listen to. The recording itself stays on GREENSTORAGE.

MacWhisper says who speaks. A voice that got a name in the app is recognized by that name from then on. The others are
Speaker 2, Speaker 3 and so on, and that count starts again every half hour. What is changed in the app, a name or a
word, gets into the Markdown file the next night.

find_claude_cues.py leaves these files alone, it only reads "... - transcriptie.md". In _ruw is what MacWhisper gave
at first, with the time of every word, what the app made of it, and the older versions of a Markdown file. Nothing is
thrown away. A night that was missed or went wrong is made up for in the next one.

launchd starts this at 03:00 (~/Library/LaunchAgents/nl.t0mm1e.transcribe-mic-pro.plist), by way of "Transcribe MIC
PRO.app": macOS does not let a bare script from launchd into Documents or on the NAS. make_app.sh builds that app.
What happened is in ~/Library/Logs/transcribe-mic-pro.log.

now:    launchctl kickstart gui/$(id -u)/nl.t0mm1e.transcribe-mic-pro
off:    launchctl bootout gui/$(id -u)/nl.t0mm1e.transcribe-mic-pro      (until the next login)
on:     launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/nl.t0mm1e.transcribe-mic-pro.plist
"""
import contextlib
import gzip
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple, Optional

SINCE = datetime(2026, 12, 22)  # recordings from before this day are left alone
MW = "/usr/local/bin/mw"  # installed by MacWhisper: Settings > Advanced > Command-Line Tool
APP = Path.home() / "Library/Application Support/MacWhisper/Database/main.sqlite"  # only read from here
FFMPEG = "/opt/homebrew/bin/ffmpeg"
# Whisper Large v3 Turbo, on this Mac. Always named here, because the model that is selected in the app can also be
# one that sends the audio to ElevenLabs, Google or Mistral.
MODEL = "whisperkit:openai_whisper-large-v3-v20240930"
PLAUD = Path.home() / "Documents/Plaud"
JOURNAL = Path.home() / "Library/Logs/transcribe-mic-pro.log"

GAP = 3  # seconds between two blocks that still are one recording
PAUSE = 2  # seconds of silence that start a new line in the transcript
LONG = 300  # characters after which a line ends anyway
PATIENCE = 1200  # seconds MacWhisper gets for one block, normally it needs about 140


class Piece(NamedTuple):
    """A few words, with the moment in the block they start and end at, in milliseconds."""
    start: int
    end: int
    speaker: Optional[str]
    text: str


class Block(NamedTuple):
    start: datetime
    end: datetime
    path: Path

    @property
    def title(self):
        """What it is called in the app."""
        return f"{self.start:%Y-%m-%d %H.%M.%S} - MIC PRO"

    @property
    def raw(self):
        return PLAUD / f"{self.start:%Y-%m-%d}/_ruw/{self.path.stem}_macwhisper.json.gz"

    @property
    def from_app(self):
        return self.raw.with_name(f"{self.path.stem}_app.json.gz")


def source():
    """The recordings on GREENSTORAGE, or None. BRAVESTORAGE has a personal_folder too, so the path can be either."""
    mounts = subprocess.run(["/sbin/mount"], stdout=subprocess.PIPE).stdout.decode()
    found = re.search(r"@GREENSTORAGE\S*/personal_folder on (/.+) \(smbfs", mounts)
    return Path(found[1]) / "MIC PRO" if found else None


def blocks(folder):
    """All blocks since SINCE, oldest first. The name tells when a block starts, the size how long it is."""
    found = []
    for entry in os.scandir(folder):
        name = re.fullmatch(r"audio_(\d{6}_\d{6})_(\d\d)bit_orig\.wav", entry.name)
        if not name:
            continue
        start = datetime.strptime(name[1], "%y%m%d_%H%M%S")
        if start >= SINCE:
            length = entry.stat().st_size / (48000 * int(name[2]) / 8)  # mono, 48 kHz
            found.append(Block(start, start + timedelta(seconds=length), Path(entry.path)))
    return sorted(found)


def recordings(found):
    """Puts blocks that follow each other together. Several microphones can be recording at the same time."""
    joined = []
    for block in found:
        for recording in joined:
            if abs((block.start - recording[-1].end).total_seconds()) <= GAP:
                recording.append(block)
                break
        else:
            joined.append([block])
    return joined


def run(*command):
    done = subprocess.run(list(map(str, command)), capture_output=True, timeout=PATIENCE)
    if done.returncode:
        said = " ".join(done.stderr.decode(errors="replace").split())
        raise RuntimeError(said or f"{command[0]} stopte met code {done.returncode}")
    return done.stdout


def save(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")  # a block counts as done when its file is there, so that has to be whole
    with gzip.open(part, "wt", encoding="utf-8") as f:
        json.dump(content, f, ensure_ascii=False)
    part.rename(path)


def load(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def transcribe(block):
    """Puts a small copy of a block in the app, which transcribes it, and keeps the result in _ruw."""
    with tempfile.TemporaryDirectory() as folder:  # the app makes its own copy of what is in here
        small = Path(folder) / f"{block.title}.m4a"
        run(FFMPEG, "-v", "error", "-i", block.path, "-ac", "1", "-c:a", "aac_at", "-b:a", "48k", small)
        options = ["--persist", "--model", MODEL, "--language", "nl", "--speakers", "--format", "json"]
        said = run(MW, "transcribe", *options, small)
    save(block.raw, {"recording": block.path.name, "model": MODEL, **json.loads(said)})


def in_app(title="% - MIC PRO"):
    """What the app has of the MIC PRO now, with all that was changed there, as {title: pieces}."""
    query = """
        select session.id, originalFilename, start, end, speaker.name, text
        from session join transcriptline on sessionId = session.id left join speaker on speaker.id = speakerID
        where originalFilename like ? order by session.dateCreated, session.id, orderIndex"""
    found, last = {}, None
    with contextlib.closing(sqlite3.connect(f"{APP.as_uri()}?mode=ro", uri=True, timeout=30)) as database:
        for session, name, start, end, speaker, text in database.execute(query, [title]):
            if session != last:  # the same block twice: the newest counts
                found[name], last = [], session
            found[name].append(Piece(start, end, speaker, text.strip()))
    return found


def pieces(block):
    """What is said in a block, as the app had it the last time, or else as MacWhisper first gave it."""
    if block.from_app.exists():
        return [Piece(*piece) for piece in load(block.from_app)["pieces"]]
    return [Piece(s["start"], s["end"], s.get("speaker"), s["text"].strip()) for s in load(block.raw)["segments"]]


def fetch(block, app):
    """Keeps what the app has of a block in _ruw. Says whether that is something else than the last time."""
    # the first two that went into the app, on 1 January 2027, have no seconds in their title
    now = app.get(block.title) or app.get(f"{block.start:%Y-%m-%d %H.%M} - MIC PRO")
    if not now or not block.raw.exists():
        return False
    changed = now != pieces(block)
    if changed or not block.from_app.exists():
        save(block.from_app, {"recording": block.path.name, "pieces": now})
    return changed


def lines(recording):
    """The text in pieces of a few sentences, each with the moment it starts and who speaks."""
    start, last, who, text = None, None, None, ""
    for block in recording:
        said = pieces(block)
        nobody = "?" if any(piece.speaker for piece in said) else "MIC PRO"  # that one is from before the speakers
        for piece in said:
            begin, speaker = block.start + timedelta(milliseconds=piece.start), piece.speaker or nobody
            if text and (speaker != who or (begin - last).total_seconds() > PAUSE or len(text) > LONG):
                yield start, who, text
                text = ""
            start, who = start if text else begin, speaker
            text = f"{text} {piece.text}".strip()
            last = block.start + timedelta(milliseconds=piece.end)
    if text:
        yield start, who, text


def hms(span):
    seconds = int(span.total_seconds())
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def write_transcript(recording):
    """Writes one recording as Markdown, in the layout of plaud_save.py. Without any text there is no file."""
    start = recording[0].start
    done = [block for block in recording if block.raw.exists()]
    text = [f"`{at:%H:%M:%S}` `+{hms(at - start)}` **{who}:** {line}\n" for at, who, line in lines(done)]
    if not text:
        return
    head = [
        "# MIC PRO\n",
        f"- Start: {start:%Y-%m-%d %H:%M:%S} (Amsterdam)",
        f"- Duur: {hms(recording[-1].end - start)}",
        "- Recorder: MIC PRO",
        f"- Model: {MODEL} (MacWhisper)",
        f"- Blokken: {len(done)} van {len(recording)}, vanaf {recording[0].path.name}\n",
        "## Transcriptie (letterlijk, ruw)\n",
    ]
    path = PLAUD / f"{start:%Y-%m-%d}/{recording[0].title} - macwhisper.md"
    if path.exists():  # more of the recording came in, or something was changed in the app
        version = 1
        while (old := path.parent / f"_ruw/{path.stem} (v{version}).md").exists():
            version += 1
        path.rename(old)
    path.write_text("\n".join(head + text), encoding="utf-8")


def journal(text):
    with open(JOURNAL, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H.%M.%S')} {text}\n")


def main():
    subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])  # no sleep halfway
    folder = source()
    if not folder:
        return journal("GREENSTORAGE is niet gekoppeld. De volgende nacht haalt het in.")
    found = recordings(blocks(folder))
    journal(f"Begonnen, te doen: {sum(not block.raw.exists() for recording in found for block in recording)}.")
    began, good, bad, in_a_row, updated = time.time(), 0, 0, 0, 0
    try:
        app = in_app()
        for recording in found:
            if any([fetch(block, app) for block in recording]):  # a list, so that no block is skipped
                write_transcript(recording)
                updated += 1
    except (OSError, sqlite3.Error) as error:
        journal(f"Kon niet zien wat er in de app veranderd is: {error}")
    for recording in reversed(found):
        new = False
        for block in recording:
            if block.raw.exists():
                continue
            try:
                transcribe(block)
                new, good, in_a_row = True, good + 1, 0
                fetch(block, in_app(block.title))
            except (OSError, RuntimeError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as error:
                journal(f"{block.path.name} is niet gelukt: {error}")
                bad, in_a_row = bad + 1, in_a_row + 1
                if in_a_row == 3:
                    break
        if new:
            write_transcript(recording)
        if in_a_row == 3:
            journal("Drie keer achter elkaar mis, ik stop. De volgende nacht probeert het opnieuw.")
            break
    done = f"uitgeschreven: {good}, niet gelukt: {bad}, bijgewerkt uit de app: {updated}"
    journal(f"Klaar, {done}, minuten: {(time.time() - began) / 60:.0f}.")


if __name__ == "__main__":
    main()
