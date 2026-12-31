#!/usr/bin/python3
"""transcribe_mic_pro: let MacWhisper transcribe the MIC PRO recordings at night, to lay next to the Plaud transcripts.

https://claude.ai/chat/c6d977be-f643-3ab3-aa30-d26e8ef168a5

A MIC PRO cuts a recording into blocks of half an hour, and Carbon Copy Cloner copies those to GREENSTORAGE. This
takes the blocks that have no transcript yet, newest recording first, and puts blocks that follow each other in one
file, in the day folder of the Plaud transcripts and with the same layout:

    2026-12-22 16.12.16 - MIC PRO - macwhisper.md

MacWhisper also says who speaks. A voice that got a name in the app, in any transcript there, is recognized here by that
name from then on. The others are Speaker 2, Speaker 3 and so on, and that count starts again every half hour.

find_claude_cues.py leaves these files alone, it only reads "... - transcriptie.md". What MacWhisper gave, with the
time of every word, is kept in _ruw. Nothing is overwritten or removed. A night that was missed or went wrong is made
up for in the next one.

launchd starts this at 03:00 (~/Library/LaunchAgents/nl.t0mm1e.transcribe-mic-pro.plist), by way of "Transcribe MIC
PRO.app": macOS does not let a bare script from launchd into Documents or on the NAS. make_app.sh builds that app.
What happened is in ~/Library/Logs/transcribe-mic-pro.log.

now:    launchctl kickstart gui/$(id -u)/nl.t0mm1e.transcribe-mic-pro
off:    launchctl bootout gui/$(id -u)/nl.t0mm1e.transcribe-mic-pro      (until the next login)
on:     launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/nl.t0mm1e.transcribe-mic-pro.plist
"""
import gzip
import json
import os
import re
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple

SINCE = datetime(2026, 12, 22)  # recordings from before this day are left alone
MW = "/usr/local/bin/mw"  # installed by MacWhisper: Settings > Advanced > Command-Line Tool
# Whisper Large v3 Turbo, on this Mac. Always named here, because the model that is selected in the app can also be
# one that sends the audio to ElevenLabs, Google or Mistral.
MODEL = "whisperkit:openai_whisper-large-v3-v20240930"
PLAUD = Path.home() / "Documents/Plaud"
JOURNAL = Path.home() / "Library/Logs/transcribe-mic-pro.log"

GAP = 3  # seconds between two blocks that still are one recording
PAUSE = 2  # seconds of silence that start a new line in the transcript
LONG = 300  # characters after which a line ends anyway
PATIENCE = 1200  # seconds MacWhisper gets for one block, normally it needs about 140


class Block(NamedTuple):
    start: datetime
    end: datetime
    path: Path

    @property
    def raw(self):
        return PLAUD / f"{self.start:%Y-%m-%d}/_ruw/{self.path.stem}_macwhisper.json.gz"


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


def transcribe(block):
    """Has MacWhisper transcribe a block, and keeps the result in _ruw."""
    command = [MW, "transcribe", "--model", MODEL, "--language", "nl", "--speakers", "--format", "json"]
    done = subprocess.run(command + [str(block.path)], capture_output=True, timeout=PATIENCE)
    if done.returncode:
        raise RuntimeError(" ".join(done.stderr.decode().split()) or f"mw stopte met code {done.returncode}")
    result = {"recording": block.path.name, "model": MODEL, **json.loads(done.stdout)}
    block.raw.parent.mkdir(parents=True, exist_ok=True)
    part = block.raw.with_suffix(".part")  # a block counts as done when its file is there, so that has to be whole
    with gzip.open(part, "wt", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    part.rename(block.raw)


def lines(recording):
    """The text in pieces of a few sentences, each with the moment it starts and who speaks."""
    start, last, who, text = None, None, None, ""
    for block in recording:
        with gzip.open(block.raw, "rt", encoding="utf-8") as f:
            segments = json.load(f)["segments"]
        nobody = "?" if any(segment.get("speaker") for segment in segments) else "MIC PRO"  # that one is from before
        for segment in segments:
            begin, speaker = block.start + timedelta(milliseconds=segment["start"]), segment.get("speaker") or nobody
            if text and (speaker != who or (begin - last).total_seconds() > PAUSE or len(text) > LONG):
                yield start, who, text
                text = ""
            start, who = start if text else begin, speaker
            text = f"{text} {segment['text'].strip()}".strip()
            last = block.start + timedelta(milliseconds=segment["end"])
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
    name = f"{start:%Y-%m-%d %H.%M.%S} - MIC PRO - macwhisper"
    path, version = PLAUD / f"{start:%Y-%m-%d}/{name}.md", 2
    while path.exists():  # more of the recording came in later
        path, version = path.with_name(f"{name} (v{version}).md"), version + 1
    path.write_text("\n".join(head + text), encoding="utf-8")


def journal(text):
    with open(JOURNAL, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H.%M.%S')} {text}\n")


def main():
    subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])  # no sleep halfway
    folder = source()
    if not folder:
        return journal("GREENSTORAGE is niet gekoppeld. De volgende nacht haalt het in.")
    found = blocks(folder)
    journal(f"Begonnen, te doen: {sum(not block.raw.exists() for block in found)}.")
    began, good, bad, in_a_row = time.time(), 0, 0, 0
    for recording in reversed(recordings(found)):
        new = False
        for block in recording:
            if block.raw.exists():
                continue
            try:
                transcribe(block)
                new, good, in_a_row = True, good + 1, 0
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
                journal(f"{block.path.name} is niet gelukt: {error}")
                bad, in_a_row = bad + 1, in_a_row + 1
                if in_a_row == 3:
                    break
        if new:
            write_transcript(recording)
        if in_a_row == 3:
            journal("Drie keer achter elkaar mis, ik stop. De volgende nacht probeert het opnieuw.")
            break
    journal(f"Klaar, uitgeschreven: {good}, niet gelukt: {bad}, minuten: {(time.time() - began) / 60:.0f}.")


if __name__ == "__main__":
    main()
