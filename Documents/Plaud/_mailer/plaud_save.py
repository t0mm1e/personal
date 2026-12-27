#!/usr/bin/env python3
"""Plaud-mailer: sla één Plaud-opname letterlijk op in de Plaud-map.

Gebruik (vanuit device_bash):
  python3 plaud_save.py FILE_ID START_AT_UTC DURATION_MS SERIAL 'NAAM' 'TRANSCRIPT_URL' ['SAMENVATTING_URL']
  python3 plaud_save.py --from-json queue/FILE_ID.json
  python3 plaud_save.py --audio-only --from-json queue/FILE_ID.json

- Downloadt transcript (json.gz) en samenvatting (md) rechtstreeks van Plaud's
  opslag via de signed links uit get_file. Niets wordt overgetypt.
- Bewaart de ruwe downloads in <dag>/_ruw/ en schrijft leesbare .md-bestanden.
- Overschrijft nooit: bestaat een bestand al, dan komt er een " (v2)", " (v3)" ... naast.
- Houdt verwerkt.tsv bij in de hoofdmap.
- Met --audio-only: downloadt alleen de audio (audio_url uit het queue-bestand) naar de
  gekoppelde map met het markeerbestand .plaud-audio-doel (HugeStorage) en houdt daar
  audio.tsv bij. Geen markeerbestand (share niet gemount): niets schrijven, status geen_doel.
- NotePin S-audio (.opus) levert Plaud sinds 12 december 2026 zonder container. Die komt er hier
  omheen, zonder hercodering (zie plaud_opus.py), met een regel per bestand in ingepakt.tsv.
- Print op het eind een JSON-regel met paden, en daarna de opgeschoonde
  samenvatting tussen markers (voor in de mail).
"""
import datetime as dt
import gzip
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse

sys.dont_write_bytecode = True  # no stray .pyc files in a folder where nothing can be deleted
import plaud_opus

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # .../Plaud
LOG = os.path.join(BASE, "verwerkt.tsv")
AUDIO_MARK = ".plaud-audio-doel"  # marker on the HugeStorage share; missing = share not mounted
AUDIO_LOG = "audio.tsv"
AUDIO_MAX_TIME = 160  # seconds per call; a device_bash call ends at 180, longer files resume
COPY_CHUNK = 2 << 20  # bytes per write when copying to the share

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Europe/Amsterdam")
except Exception:  # fallback: EU-zomertijd zelf uitrekenen
    TZ = None


def to_local(utc_str):
    t = dt.datetime.fromisoformat(utc_str.replace("Z", "")).replace(tzinfo=dt.timezone.utc)
    if TZ is not None:
        return t.astimezone(TZ)
    y = t.year
    def last_sunday(month):
        d = dt.datetime(y, month, 31 if month in (3, 10) else 30, 1, tzinfo=dt.timezone.utc)
        return d - dt.timedelta(days=(d.weekday() + 1) % 7)
    off = 2 if last_sunday(3) <= t < last_sunday(10) else 1
    return t.astimezone(dt.timezone(dt.timedelta(hours=off)))


def safe(name):
    name = re.sub(r'[\\/:*?"<>|\n\r\t]+', " ", name).strip()
    return re.sub(r"\s+", " ", name)[:120] or "opname"


def clean_title(name, start):
    """Plaud-naam opschonen: '11-25 Winkelgesprek: Tas' -> 'Winkelgesprek - Tas'."""
    n = name.strip()
    n = re.sub(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?$", "", n)  # alleen een tijdstempel
    n = re.sub(rf"^{start.strftime('%m-%d')}\s+", "", n)                 # '11-25 ' ervoor
    n = re.sub(r"\s*:\s+", " - ", n)
    return safe(n) if n else "zonder titel"


def stem_for(name, start):
    """Groot naar klein: '2026-11-25 15.34 - Winkelgesprek - Tas'."""
    return f"{start.strftime('%Y-%m-%d %H.%M')} - {clean_title(name, start)}"


def unique(path):
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{root} (v{n}){ext}"):
        n += 1
    return f"{root} (v{n}){ext}"


def fetch(url, dest):
    r = subprocess.run(["curl", "-sS", "--fail", "--max-time", "120", "-o", dest, url],
                       capture_output=True, text=True)
    if r.returncode != 0:
        if os.path.exists(dest):
            os.remove(dest)
        raise RuntimeError(f"download mislukt ({dest.rsplit('/', 1)[-1]}): {r.stderr.strip()[:200]}")


def read_text(path):
    with open(path, "rb") as f:
        b = f.read()
    while b[:2] == b"\x1f\x8b":  # Plaud bewaart sommige bestanden gezipt
        b = gzip.decompress(b)
    return b.decode("utf-8")


def hms(ms):
    s = int(ms // 1000)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def already_done(file_id):
    if not os.path.exists(LOG):
        return False
    with open(LOG, encoding="utf-8") as f:
        return any(line.split("\t", 1)[0] == file_id for line in f)


def now_local():
    n = dt.datetime.now(dt.timezone.utc)
    return (n.astimezone(TZ) if TZ else n).strftime("%Y-%m-%d %H:%M:%S")


def audio_root():
    """The connected folder that holds the marker file, or None when the share is not mounted."""
    mnt = os.path.dirname(BASE)
    for d in sorted(os.listdir(mnt)):
        p = os.path.join(mnt, d)
        if os.path.isfile(os.path.join(p, AUDIO_MARK)):
            return p
    return None


def audio_done(root, file_id):
    log = os.path.join(root, AUDIO_LOG)
    if not os.path.exists(log):
        return False
    with open(log, encoding="utf-8") as f:
        return any(line.split("\t", 1)[0] == file_id for line in f)


def remote_size(url):
    """Total size behind a signed link, via a 1-byte range request; None if unknown."""
    r = subprocess.run(["curl", "-sS", "--fail", "-r", "0-0", "-D", "-", "-o", "/dev/null",
                        "--max-time", "30", url], capture_output=True, text=True)
    m = re.search(r"(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+)", r.stdout)
    return int(m.group(1)) if m else None


def local_tmp():
    """A folder outside the share, for the bare NotePin S download until the container is on it."""
    d = os.path.join(tempfile.gettempdir(), "plaud_audio")
    os.makedirs(d, exist_ok=True)
    return d


def store_opus(fetched, part, file_id, deadline):
    """Write NotePin S audio to the share, in an Ogg container when Plaud left that out.

    The container file comes out the same every time, so the next call can simply go on with a
    copy that was cut off. Returns the audio it wrapped (b"" when there was nothing to wrap, None
    when time ran out) and the size of the whole file.
    """
    bare = plaud_opus.read(fetched)
    wrapped = plaud_opus.is_bare(bare)
    data = plaud_opus.wrap(bare, file_id) if wrapped else bare
    have = os.path.getsize(part) if os.path.exists(part) else 0
    with open(part, "r+b" if have else "wb") as f:
        if have and f.read(have) != data[:have]:  # not the start of this file: begin again
            f.seek(0)
            f.truncate()
            have = 0
        f.seek(have)
        for pos in range(have, len(data), COPY_CHUNK):
            if time.time() > deadline:
                return None, len(data)
            f.write(data[pos:pos + COPY_CHUNK])
            f.flush()
            os.fsync(f.fileno())  # a slow share would otherwise only show when closing the file
    stored = plaud_opus.read(part, fresh=True)
    if (plaud_opus.unwrap(stored)[0] != bare) if wrapped else (stored != data):
        raise RuntimeError("audio op HugeStorage is niet gelijk aan de download")
    return (bare if wrapped else b""), len(data)


def save_audio(q, force=False):
    """Download the recording's audio as-is into a date folder on the share. Never overwrites.

    A long file can take more than one call: the unfinished download stays as a hidden .part
    file and the next call resumes it (status "deels"), also with a fresh signed link.
    """
    file_id = q["id"]
    url = q.get("audio_url") or ""
    if not url:
        return {"file_id": file_id, "audio": "geen_url"}
    root = audio_root()
    if root is None:
        return {"file_id": file_id, "audio": "geen_doel"}
    if audio_done(root, file_id) and not force:
        return {"file_id": file_id, "audio": "al_aanwezig"}
    start = to_local(q["start_at"])
    day = os.path.join(root, start.strftime("%Y-%m-%d"))
    os.makedirs(day, exist_ok=True)
    ext = os.path.splitext(urllib.parse.urlparse(url).path)[1] or ".mp3"
    part = os.path.join(local_tmp() if ext == ".opus" else day, f".{file_id}{ext}.part")
    t0 = time.time()
    total = remote_size(url)
    have = os.path.getsize(part) if os.path.exists(part) else 0
    rc = 0
    if not (total and have == total):
        cmd = ["curl", "-sS", "--fail", "--max-time", str(AUDIO_MAX_TIME), "-o", part, url]
        if 0 < have < (total or have + 1):
            cmd[1:1] = ["-C", str(have)]  # resume; curl appends to the .part file
        r = subprocess.run(cmd, capture_output=True, text=True)
        rc = r.returncode
        if rc not in (0, 28):  # 28 = time limit reached, resume on the next call
            raise RuntimeError(f"audio-download mislukt: {r.stderr.strip()[:200]}")
    size = os.path.getsize(part) if os.path.exists(part) else 0
    secs = round(time.time() - t0, 1)
    if rc == 28 or (total and size < total):
        return {"file_id": file_id, "audio": "deels", "mb": round(size / 1e6, 1),
                "van_mb": round(total / 1e6, 1) if total else None, "seconden": secs}
    if size == 0:
        raise RuntimeError("audio-download leeg")
    if total and size != total:
        raise RuntimeError(f"audio-grootte klopt niet: {size} van {total} bytes")
    bare, extra, fetched = b"", {}, None
    if ext == ".opus":  # NotePin S
        fetched, part = part, os.path.join(day, f".{file_id}.container{ext}.part")
        bare, total = store_opus(fetched, part, file_id, t0 + AUDIO_MAX_TIME)
        size = os.path.getsize(part)
        secs = round(time.time() - t0, 1)
        if bare is None:
            return {"file_id": file_id, "audio": "deels", "mb": round(size / 1e6, 1),
                    "van_mb": round(total / 1e6, 1), "seconden": secs}
        if bare:
            extra = {"ingepakt": True}
        elif not plaud_opus.is_ogg(plaud_opus.read(part)):
            extra = {"let_op": "onbekend audioformaat, ongewijzigd opgeslagen"}
    final = unique(os.path.join(day, stem_for(q["name"], start) + ext))
    os.rename(part, final)
    dur_ms = int(q.get("duration") or 0)
    kbps = round(size * 8 / dur_ms, 1) if dur_ms else ""
    log = os.path.join(root, AUDIO_LOG)
    new_log = not os.path.exists(log)
    with open(log, "a", encoding="utf-8") as f:
        if new_log:
            f.write("file_id\tstart_local\tnaam\tduur\tbytes\tkbps\tbestand\tgedownload_op\n")
        f.write("\t".join([file_id, start.strftime("%Y-%m-%d %H:%M:%S"), q["name"].replace("\t", " "),
                           hms(dur_ms), str(size), str(kbps), os.path.relpath(final, root),
                           now_local()]) + "\n")
    if bare:
        plaud_opus.log_wrap(root, file_id, os.path.relpath(final, root), bare, size)
    if fetched:
        os.remove(fetched)  # only the copy outside the share
    return {"file_id": file_id, "audio": "ok", "bestand": os.path.relpath(final, root),
            "mb": round(size / 1e6, 1), "kbps": kbps, "seconden": secs, **extra}


def main():
    a = sys.argv[1:]
    force = "--force" in a
    audio_only = "--audio-only" in a
    a = [x for x in a if x not in ("--force", "--audio-only")]
    if len(a) == 2 and a[0] == "--from-json":
        # queue-bestand: {"id","name","start_at","duration","serial_number","transcript_url","summary_url"}
        with open(a[1], encoding="utf-8") as f:
            q = json.load(f)
        if audio_only:  # optional "audio_url" in the queue file; transcript is not touched
            print(json.dumps(save_audio(q, force), ensure_ascii=False))
            return
        a = [q["id"], q["start_at"], str(q["duration"]), str(q.get("serial_number") or "?"),
             q["name"], q["transcript_url"], q.get("summary_url") or ""]
    elif audio_only:
        sys.exit(__doc__)
    if len(a) < 6:
        sys.exit(__doc__)
    file_id, start_utc, dur_ms, serial, name, t_url = a[:6]
    s_url = a[6] if len(a) > 6 and a[6] else None

    if already_done(file_id) and not force:
        print(json.dumps({"file_id": file_id, "status": "al_verwerkt"}))
        return

    start = to_local(start_utc)
    day = os.path.join(BASE, start.strftime("%Y-%m-%d"))
    raw = os.path.join(day, "_ruw")
    os.makedirs(raw, exist_ok=True)

    # 1. ruwe downloads, letterlijk zoals Plaud ze bewaart
    t_gz = unique(os.path.join(raw, f"{file_id}_transcript.json.gz"))
    fetch(t_url, t_gz)
    s_raw = None
    if s_url:
        s_raw = unique(os.path.join(raw, f"{file_id}_samenvatting.md"))
        fetch(s_url, s_raw)
    meta = {"file_id": file_id, "name": name, "start_at_utc": start_utc,
            "start_local": start.isoformat(), "duration_ms": int(dur_ms), "serial_number": serial}
    with open(unique(os.path.join(raw, f"{file_id}_meta.json")), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    # 2. alles eerst inlezen; pas schrijven als alles gelukt is
    segs = json.loads(read_text(t_gz))
    if isinstance(segs, dict):
        segs = segs.get("segments") or segs.get("data") or []
    summary_clean = ""
    if s_raw:
        txt = read_text(s_raw)
        txt = re.sub(r"\[[^\]]*\]\(plaud://[^)]*\)", "", txt)
        txt = re.sub(r"[ \t]+\n", "\n", txt)
        summary_clean = re.sub(r"\n{3,}", "\n\n", txt).strip()

    stem = stem_for(name, start)
    header = (f"# {name}\n\n"
              f"- Start: {start.strftime('%Y-%m-%d %H:%M:%S')} (Amsterdam)\n"
              f"- Duur: {hms(int(dur_ms))}\n"
              f"- Recorder: {serial}\n"
              f"- Plaud-id: {file_id}\n")
    lines = [header + f"- Segmenten: {len(segs)}\n", "## Transcriptie (letterlijk, ruw)\n"]
    for s in segs:
        st = int(s.get("start_time", 0))
        clock = (start + dt.timedelta(milliseconds=st)).strftime("%H:%M:%S")
        spk = s.get("speaker") or s.get("original_speaker") or "?"
        txt = (s.get("content") or "").strip()
        lines.append(f"`{clock}` `+{hms(st)}` **{spk}:** {txt}\n")
    t_md = unique(os.path.join(day, f"{stem} - transcriptie.md"))
    with open(t_md, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    # 3. leesbare samenvatting (zonder plaud://-app-links)
    s_md = ""
    if s_raw:
        s_md = unique(os.path.join(day, f"{stem} - samenvatting.md"))
        with open(s_md, "w", encoding="utf-8") as f:
            f.write(header + "\n## Samenvatting (Plaud)\n\n" + summary_clean + "\n")

    # 4. logboek
    new_log = not os.path.exists(LOG)
    with open(LOG, "a", encoding="utf-8") as f:
        if new_log:
            f.write("file_id\tstart_local\tnaam\tsegmenten\ttranscriptie\tsamenvatting\tverwerkt_op\n")
        f.write("\t".join([file_id, start.strftime("%Y-%m-%d %H:%M:%S"), name.replace("\t", " "),
                           str(len(segs)), os.path.relpath(t_md, BASE),
                           os.path.relpath(s_md, BASE) if s_md else "",
                           dt.datetime.now(dt.timezone.utc).astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S")
                           if TZ else dt.datetime.utcnow().isoformat()]) + "\n")

    print(json.dumps({"file_id": file_id, "status": "ok", "segmenten": len(segs),
                      "transcriptie": os.path.relpath(t_md, BASE),
                      "samenvatting": os.path.relpath(s_md, BASE) if s_md else None,
                      "start_local": start.strftime("%Y-%m-%d %H:%M"), "duur": hms(int(dur_ms))},
                     ensure_ascii=False))
    if summary_clean:
        print("===SAMENVATTING===")
        print(summary_clean)
        print("===EINDE===")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(json.dumps({"status": "fout", "melding": str(e)}, ensure_ascii=False))
        sys.exit(1)
