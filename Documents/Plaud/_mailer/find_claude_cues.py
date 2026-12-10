#!/usr/bin/env python3
"""Find spoken cues addressed to Claude in Plaud transcripts.

Scans transcript files (Plaud/<date>/... - transcriptie.md) modified in the last
WINDOW_DAYS days, picks out lines where a (mis-transcribed) form of "Claude" is
used to address Claude, merges near-identical hits from parallel recorders and
prints the ones not reported before as JSON.

  python3 find_claude_cues.py           list new cues, keep them as pending
  python3 find_claude_cues.py --mark    after the digest is written: mark the
                                        pending cues as reported

Nothing is ever deleted: the seen list is append-only.
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)  # the Plaud folder
SEEN = os.path.join(HERE, "claude_cues_seen.tsv")
PENDING = os.path.join(HERE, "claude_cues_pending.json")
WINDOW_DAYS = 4
MERGE_SECONDS = 90  # hits closer than this count as the same moment

# Forms of "Claude" the transcription produces (seen in real transcripts or likely).
NAME = re.compile(
    r"\b(claude|claud|clode|clood|cloud|klaud|klaude|klaut|klauwt|kloot|klood|klod|kloud|klout|clout)\b",
    re.I,
)
GREETINGS = {"hey", "hee", "hé", "hè", "hoi", "hi", "zeg", "oké", "oke", "okay", "ok"}
SOFT_OPENERS = GREETINGS | {"en", "ja", "nee", "nou", "dus", "maar"}
# A name at the start of a sentence counts as address when one of these follows.
ADDRESS_NEXT = {
    "jij", "je", "kun", "kunt", "wil", "wilt", "kijk", "zoek", "noteer", "onthoud",
    "neem", "haal", "zet", "maak", "schrijf", "check", "vertel", "wat", "hoe",
    "waarom", "ben", "heb", "weet", "ga", "doe", "lees", "help", "zou", "mag",
}
# "de cloud", "in de cloud", "Google Cloud": not an address.
NOT_ADDRESS_PREV = {
    "de", "het", "een", "die", "dat", "the", "a", "in", "naar", "google",
    "icloud", "eigen", "mijn", "jouw", "onze", "van", "op", "met",
}
NOTE_WORDS = re.compile(
    r"\b(notitie|noteer|noteren|onthoud|inbox|herinner\w*|voor later|uitzoeken|neem\b.{0,30}\bmee)\b",
    re.I,
)
LINE = re.compile(r"^`(\d\d:\d\d:\d\d)` `\+(\d+):(\d\d):(\d\d)` \*\*(.+?):\*\* (.*)$")
START = re.compile(r"^- Start: (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", re.M)
WORD = re.compile(r"[\wÀ-ÿ']+")


def words(s):
    return [w.lower() for w in WORD.findall(s)]


def is_address(text, m):
    before = text[: m.start()]
    after = text[m.end():]
    prev_words = words(before[-40:])
    prev = prev_words[-1] if prev_words else ""
    nxt = (words(after[:40]) or [""])[0]
    if prev in NOT_ADDRESS_PREV:
        return False
    if after.lstrip().startswith((",", "!", "?")):
        return True
    if prev in GREETINGS:
        return True
    # Start of the utterance or of a sentence, optionally after a soft opener.
    stripped = re.sub(r"[\s,!.]+$", "", before)
    sentence_start = before.strip() == "" or re.search(r"[.!?]\s*$", before) is not None
    if not sentence_start and prev in SOFT_OPENERS:
        rest = stripped[: len(stripped) - len(prev)] if stripped.lower().endswith(prev) else stripped
        sentence_start = rest.strip() == "" or re.search(r"[.!?]\s*$", rest) is not None
    return sentence_start and nxt in ADDRESS_NEXT


def load_seen():
    seen = []
    if os.path.exists(SEEN):
        with open(SEEN, encoding="utf-8") as f:
            for row in f:
                parts = row.rstrip("\n").split("\t")
                if parts and parts[0]:
                    try:
                        seen.append(datetime.strptime(parts[0], "%Y-%m-%d %H:%M:%S"))
                    except ValueError:
                        pass
    return seen


def scan():
    cutoff = time.time() - WINDOW_DAYS * 86400
    hits = []
    files = 0
    for day in sorted(os.listdir(BASE)):
        ddir = os.path.join(BASE, day)
        if not (os.path.isdir(ddir) and re.match(r"\d{4}-\d\d-\d\d$", day)):
            continue
        for name in sorted(os.listdir(ddir)):
            if not name.endswith("transcriptie.md"):
                continue
            path = os.path.join(ddir, name)
            if os.path.getmtime(path) < cutoff:
                continue
            files += 1
            with open(path, encoding="utf-8", errors="replace") as f:
                content = f.read()
            sm = START.search(content)
            if not sm:
                continue
            start = datetime.strptime(sm.group(1), "%Y-%m-%d %H:%M:%S")
            lines = [LINE.match(l) for l in content.splitlines()]
            lines = [l for l in lines if l]
            for i, lm in enumerate(lines):
                text = lm.group(6)
                pos = next((m.start() for m in NAME.finditer(text) if is_address(text, m)), None)
                if pos is None:
                    continue
                # Transcript lines can be very long: keep a window around the cue.
                lo, hi = max(0, pos - 150), pos + 450
                excerpt = ("…" if lo > 0 else "") + text[lo:hi] + ("…" if hi < len(text) else "")
                when = start + timedelta(
                    hours=int(lm.group(2)), minutes=int(lm.group(3)), seconds=int(lm.group(4))
                )

                def ctx(j, limit):
                    l = lines[j]
                    return f"{l.group(5)}: {l.group(6)[:limit]}"

                hits.append({
                    "when": when,
                    "speaker": lm.group(5),
                    "text": excerpt,
                    "note_word": bool(NOTE_WORDS.search(text[pos:pos + 200])),
                    "before": [ctx(j, 200) for j in range(max(0, i - 1), i)],
                    "after": [ctx(j, 300) for j in range(i + 1, min(len(lines), i + 3))],
                    "sources": [f"{day}/{name}"],
                })
    hits.sort(key=lambda h: h["when"])
    merged = []
    for h in hits:
        if merged and (h["when"] - merged[-1]["when"]).total_seconds() <= MERGE_SECONDS:
            m = merged[-1]
            m["sources"] += [s for s in h["sources"] if s not in m["sources"]]
            m["note_word"] = m["note_word"] or h["note_word"]
            if len(h["text"]) > len(m["text"]):
                for k in ("speaker", "text", "before", "after"):
                    m[k] = h[k]
        else:
            merged.append(h)
    return merged, files


def main():
    if "--mark" in sys.argv:
        pending = json.load(open(PENDING, encoding="utf-8")) if os.path.exists(PENDING) else []
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(SEEN, "a", encoding="utf-8") as f:
            for p in pending:
                f.write(f"{p['when']}\t{p['first_source']}\t{stamp}\n")
        with open(PENDING, "w", encoding="utf-8") as f:
            json.dump([], f)
        print(json.dumps({"marked": len(pending)}))
        return
    seen = load_seen()
    merged, files = scan()
    new = [
        h for h in merged
        if not any(abs((h["when"] - s).total_seconds()) <= MERGE_SECONDS for s in seen)
    ]
    with open(PENDING, "w", encoding="utf-8") as f:
        json.dump(
            [{"when": h["when"].strftime("%Y-%m-%d %H:%M:%S"), "first_source": h["sources"][0]} for h in new],
            f,
        )
    out = []
    for h in new:
        d = dict(h)
        d["when"] = h["when"].strftime("%Y-%m-%d %H:%M:%S")
        out.append(d)
    print(json.dumps({"scanned_files": files, "window_days": WINDOW_DAYS, "new": out}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
