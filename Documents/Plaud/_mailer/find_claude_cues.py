#!/usr/bin/env python3
"""Find spoken cues addressed to Claude in Plaud transcripts.

Scans transcript files (Plaud/<date>/... - transcriptie.md, also "(v2)" and up)
modified in the last WINDOW_DAYS days for (mis-transcribed) forms of "Claude".
Rather a false positive than a false negative: nothing with the name in it is
dropped silently. The output is JSON with two lists of what was not shown before:

  new        lines that seem to address Claude, with context. Hits from parallel
             recorders and hits within MERGE_SECONDS are merged; what is said
             there in other words is kept under "also".
  mentions   every other line with the name in it, as a short excerpt.

  python3 find_claude_cues.py           list new cues, keep them as pending
  python3 find_claude_cues.py --mark    after the digest is written: mark the
                                        pending cues as reported

Nothing is ever deleted: the seen list is append-only.
"""
import difflib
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
MENTIONS_INFO = (
    "Other lines with the name in them, mostly talk about Claude or the cloud. "
    "The rules saw no address here, but they miss some: a line that does address "
    "Claude is a cue like the ones under 'new'. The rest needs no report."
)

FILE = re.compile(r"transcriptie(?: \(v\d+\))?\.md$")
# Forms of "Claude" the transcription produces (seen in real transcripts or likely).
NAME = re.compile(
    r"\b(claudes?|clauds?|claus|clau|clode|clood|clouds?|cloude|clout|glaude|"
    r"klaude?|klaus|klau|klaut|klauwt|klod|klood|kloot|kloude?|klout)\b"
    # Everyday words that are sometimes a misheard "Claude": only after a greeting.
    r"|(?:(?<=\bhey )|(?<=\bhey, )|(?<=\bhé )|(?<=\bhé, )|(?<=\bhè )|(?<=\bhè, ))"
    r"(?:flauwt?|blauwt?|klauw|klopt|plaud)\b",
    re.I,
)
GREETINGS = {
    "hey", "hee", "hé", "hè", "he", "ee", "hoi", "hi", "hallo", "yo", "zeg",
    "oké", "oke", "okay", "ok", "sorry", "bedankt", "dankjewel", "goedemorgen",
    "goedenavond", "welterusten",
}
SOFT_OPENERS = GREETINGS | {"en", "ja", "nee", "nou", "dus", "maar"}
# A name at the start of a sentence counts as address when one of these follows.
ADDRESS_NEXT = {
    "jij", "je", "kun", "kunt", "wil", "wilt", "kijk", "zoek", "noteer", "onthoud",
    "neem", "haal", "zet", "maak", "schrijf", "check", "vertel", "wat", "hoe",
    "waarom", "ben", "heb", "weet", "ga", "doe", "lees", "help", "zou", "mag",
    "stuur", "geef", "vraag", "laat", "denk", "leg", "reken", "bewaar", "herinner",
    "luister", "hoor", "zie", "snap", "waar", "wie", "wanneer", "welke", "stop",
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
    prev = (words(before[-40:]) or [""])[-1]
    nxt = (words(after[:40]) or [""])[0]
    closes = after.strip() == "" or after.lstrip()[0] in ",.!?"
    # "Hoor je dat, Claude?", "Heb je dat Claude."
    if closes and re.search(r"\bje dat\W*$", before, re.I):
        return True
    # Only right in front of the name: "de Claude", not "weet ik niet van de, Claude".
    if prev in NOT_ADDRESS_PREV and re.search(r"\w\s*$", before):
        return False
    if after.lstrip().startswith((",", "!", "?")):
        return True
    if prev in GREETINGS:
        return True
    # The name on its own, or closing a sentence: "Ja, daar, Claude."
    if closes and (before.strip() == "" or before.rstrip().endswith(",")):
        return True
    # Start of the utterance or of a sentence, optionally after a soft opener.
    stripped = re.sub(r"[\s,!.]+$", "", before)
    sentence_start = before.strip() == "" or re.search(r"[.!?]\s*$", before) is not None
    if not sentence_start and prev in SOFT_OPENERS:
        rest = stripped[: len(stripped) - len(prev)] if stripped.lower().endswith(prev) else stripped
        sentence_start = rest.strip() == "" or re.search(r"[.!?]\s*$", rest) is not None
    return sentence_start and nxt in ADDRESS_NEXT


def excerpt(text, pos, left, right):
    """A window around the name: transcript lines can be very long."""
    lo, hi = max(0, pos - left), pos + right
    return ("…" if lo > 0 else "") + text[lo:hi] + ("…" if hi < len(text) else "")


def covered(core, text):
    """Does text hold (roughly) the same words as core?"""
    blocks = difflib.SequenceMatcher(None, text.lower(), core.lower(), autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size >= 4) >= 0.5 * len(core)


def load_seen():
    """Moments shown before, as (time, kind). Rows without a kind are cues."""
    seen = []
    if os.path.exists(SEEN):
        with open(SEEN, encoding="utf-8") as f:
            for row in f:
                parts = row.rstrip("\n").split("\t")
                try:
                    when = datetime.strptime(parts[0], "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    continue
                seen.append((when, parts[3] if len(parts) > 3 else "cue"))
    return seen


def close(a, b):
    return abs((a - b).total_seconds()) <= MERGE_SECONDS


def read_hits():
    """Every transcript line in the window with the name in it, and the file count."""
    cutoff = time.time() - WINDOW_DAYS * 86400
    hits = []
    files = 0
    for day in sorted(os.listdir(BASE)):
        ddir = os.path.join(BASE, day)
        if not (os.path.isdir(ddir) and re.match(r"\d{4}-\d\d-\d\d$", day)):
            continue
        for name in sorted(os.listdir(ddir)):
            if not FILE.search(name):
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

            def ctx(j, limit):
                return f"{lines[j].group(5)}: {lines[j].group(6)[:limit]}"

            for i, lm in enumerate(lines):
                text = lm.group(6)
                names = list(NAME.finditer(text))
                if not names:
                    continue
                m = next((n for n in names if is_address(text, n)), None)
                kind = "cue" if m else "mention"
                pos = (m or names[0]).start()
                hits.append({
                    "kind": kind,
                    "when": start + timedelta(
                        hours=int(lm.group(2)), minutes=int(lm.group(3)), seconds=int(lm.group(4))
                    ),
                    "speaker": lm.group(5),
                    "text": excerpt(text, pos, 150, 450),
                    "short": excerpt(text, pos, 110, 140),
                    "core": text[max(0, pos - 45): pos + 75],
                    "note_word": bool(NOTE_WORDS.search(text[pos:pos + 200])),
                    "before": [ctx(j, 200) for j in range(max(0, i - 1), i)],
                    "after": [ctx(j, 300) for j in range(i + 1, min(len(lines), i + 3))],
                    "source": f"{day}/{name}",
                })
    hits.sort(key=lambda h: h["when"])
    return hits, files


def scan():
    hits, files = read_hits()
    groups = []
    for h in hits:
        if h["kind"] == "cue":
            if groups and close(h["when"], groups[-1][0]["when"]):
                groups[-1].append(h)
            else:
                groups.append([h])
    loose = []
    for h in hits:
        if h["kind"] == "mention":
            near = next((g for g in groups if close(h["when"], g[0]["when"])), None)
            (near if near is not None else loose).append(h)

    cues = []
    for g in groups:
        main = max((h for h in g if h["kind"] == "cue"), key=lambda h: len(h["text"]))
        shown = [main["text"]]
        also = []
        for h in sorted(g, key=lambda h: h["when"]):
            if not any(covered(h["core"], t) for t in shown):
                shown.append(h["short"])
                also.append(f"{h['when']:%H:%M:%S} {h['speaker']}: {h['short']}")
        cues.append({
            "when": g[0]["when"],
            "speaker": main["speaker"],
            "text": main["text"],
            "also": also,
            "note_word": any(h["note_word"] for h in g),
            "before": main["before"],
            "after": main["after"],
            "sources": list(dict.fromkeys(h["source"] for h in g)),
        })

    mentions = []
    for h in loose:
        if mentions and close(h["when"], mentions[-1]["when"]):
            m = mentions[-1]
            if not any(covered(h["core"], t) for t in m["text"]):
                m["text"].append(h["short"])
        else:
            mentions.append({"when": h["when"], "text": [h["short"]], "source": h["source"]})
    return cues, mentions, files


def main():
    if "--mark" in sys.argv:
        pending = json.load(open(PENDING, encoding="utf-8")) if os.path.exists(PENDING) else []
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(SEEN, "a", encoding="utf-8") as f:
            for p in pending:
                f.write(f"{p['when']}\t{p['first_source']}\t{stamp}\t{p.get('kind', 'cue')}\n")
        with open(PENDING, "w", encoding="utf-8") as f:
            json.dump([], f)
        print(json.dumps({"marked": len(pending)}))
        return
    seen = load_seen()
    cues, mentions, files = scan()
    # A cue is only held back by an earlier cue, a mention by anything shown before.
    new = [c for c in cues if not any(k == "cue" and close(c["when"], s) for s, k in seen)]
    rest = [m for m in mentions if not any(close(m["when"], s) for s, _ in seen)]
    pending = [("cue", c["when"], c["sources"][0]) for c in new]
    pending += [("mention", m["when"], m["source"]) for m in rest]
    with open(PENDING, "w", encoding="utf-8") as f:
        json.dump([{"when": str(w), "first_source": s, "kind": k} for k, w, s in pending], f)
    for d in new + rest:
        d["when"] = str(d["when"])
    print(json.dumps({
        "scanned_files": files,
        "window_days": WINDOW_DAYS,
        "new": new,
        "mentions_info": MENTIONS_INFO,
        "mentions": rest,
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
