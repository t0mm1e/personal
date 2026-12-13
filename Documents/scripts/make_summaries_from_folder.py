#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf", "openpyxl", "xlrd"]
# ///
"""Summarize every document in a folder with a local model (Ollama).

Source conversation: https://claude.ai/chat/b5baf9a0-f2d4-49d3-b4e1-32d1a0b245ba

The folder is only read, never written. Per file the script pulls out the text
(PDF, Word, Excel, PowerPoint, e-mail with its attachments, plain text, HTML;
scans and images go to the model as pictures), asks the model for a short
summary in a fixed Dutch format, and writes:

  <uit>/INDEX.md      one line per file: date, kind, one sentence, link
  <uit>/index.jsonl   the same as JSON, one object per file
  <uit>/inhoud/       per distinct content: the summary (.md) and its fields (.json)
  <uit>/log.jsonl     append-only log of every run and every file

<uit> defaults to ~/Documents/samenvattingen/<folder name>/<model>/.

Summaries are stored under the file's SHA-256 plus a hash of the prompt. A
rerun only does new or changed files, identical files are done once, and no
summary is ever overwritten: another model or another --vraag gives new files
next to the old ones. INDEX.md, index.jsonl and hashes.json are views that are
rebuilt on every run.

Usage:
  uv run make_summaries_from_folder.py ~/map --max 5          # try a few first
  uv run make_summaries_from_folder.py ~/map --alleen-lezen   # extraction only, no model
  uv run make_summaries_from_folder.py ~/map \\
      --vraag "Zegt dit stuk iets over ...?" \\
      --rubrieken ~/map_met_genummerde_submappen \\
      --achtergrond "Een regel context voor het model."

Needs Ollama with the model pulled:  ollama pull gemma4:26b-mlx
Old .doc/.rtf/.odt files and .heic images are read with macOS textutil and sips.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import email
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from email import policy
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

DEFAULT_MODEL = "gemma4:26b-mlx"
DEFAULT_ROOT = "~/Documents/samenvattingen"
PROMPT_VERSION = "1"  # bump when the prompt changes in a way that should redo summaries

TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".srt", ".vtt",
            ".log", ".yaml", ".yml", ".xml", ".ics", ".vcf"}
HTML_EXT = {".html", ".htm", ".xhtml"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp",
             ".heic", ".heif"}
TEXTUTIL_EXT = {".doc", ".rtf", ".odt", ".webarchive", ".wordml"}
AV_EXT = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg", ".opus", ".aif", ".aiff",
          ".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".3gp"}
ARCHIVE_EXT = {".zip", ".gz", ".tgz", ".tar", ".7z", ".rar", ".dmg", ".iso", ".bz2", ".xz"}
IWORK_EXT = {".pages", ".numbers", ".key"}
# Folders that macOS shows as a single file: listed as skipped, not walked into.
PACKAGE_EXT = IWORK_EXT | {".app", ".rtfd", ".photoslibrary", ".bundle", ".framework",
                           ".imovielibrary", ".fcpbundle", ".logicx", ".band"}
JUNK_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini", "Icon\r"}
# Attachment types inside an e-mail whose text is added to the mail's text.
ATTACHMENT_EXT = {".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".txt", ".md", ".csv",
                  ".html", ".htm", ".doc", ".rtf"}


@dataclass
class Extract:
    kind: str                                   # "text", "images" or "skip"
    text: str = ""
    images: list = field(default_factory=list)  # PNG/JPEG bytes
    note: str = ""                              # how the file was read
    reason: str = ""                            # why it was skipped
    clipped: bool = False


# --- text helpers -----------------------------------------------------------

def tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clip(text: str, max_chars: int) -> tuple[str, bool]:
    """Keep the beginning and the end of a long text."""
    if len(text) <= max_chars:
        return text, False
    head = int(max_chars * 0.75)
    tail = max_chars - head
    return text[:head] + "\n\n[... middenstuk weggelaten ...]\n\n" + text[-tail:], True


def read_text_file(p: Path) -> str:
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def nl_number(n: int) -> str:
    return f"{n:,}".replace(",", ".")


class _HTMLText(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
             "table", "section", "article", "blockquote", "pre", "hr"}
    HIDDEN = {"script", "style", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.HIDDEN:
            self.hidden += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_endtag(self, tag):
        if tag in self.HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def html_to_text(s: str) -> str:
    parser = _HTMLText()
    parser.feed(s)
    parser.close()
    return "".join(parser.parts)


# --- extractors -------------------------------------------------------------

def _pymupdf():
    try:
        import pymupdf
    except ImportError:  # older releases only have the old module name
        import fitz as pymupdf
    return pymupdf


def from_pdf(p: Path, scan_pages: int) -> Extract:
    pymupdf = _pymupdf()
    with pymupdf.open(p) as doc:
        if doc.needs_pass:
            return Extract("skip", reason="pdf met wachtwoord")
        n = doc.page_count
        texts = [page.get_text() for page in doc]
        chars = sum(len(t.strip()) for t in texts)
        if n and chars / n >= 40:
            return Extract("text", "\n\n".join(texts), note=f"pdf, {n} pagina's")
        # Hardly any text layer: probably a scan. Send the first pages as pictures.
        images = [doc[i].get_pixmap(dpi=110).tobytes("png") for i in range(min(n, scan_pages))]
    if not images:
        return Extract("skip", reason="lege pdf")
    return Extract("images", tidy("\n\n".join(texts)), images,
                   note=f"scan, pagina 1-{len(images)} van {n} als afbeelding")


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _w_text(el) -> str:
    out = []
    for node in el.iter():
        if node.tag == W + "t" and node.text:
            out.append(node.text)
        elif node.tag == W + "tab":
            out.append("\t")
        elif node.tag in (W + "br", W + "cr"):
            out.append("\n")
    return "".join(out)


def from_docx(p: Path) -> Extract:
    with zipfile.ZipFile(p) as z:
        names = set(z.namelist())
        body = ET.fromstring(z.read("word/document.xml")).find(W + "body")
        parts = []
        for el in (list(body) if body is not None else []):
            if el.tag == W + "p":
                parts.append(_w_text(el))
            elif el.tag == W + "tbl":
                for tr in el.findall(W + "tr"):
                    cells = [" ".join(_w_text(q) for q in tc.iter(W + "p")).strip()
                             for tc in tr.findall(W + "tc")]
                    parts.append(" | ".join(cells))
            elif el.tag == W + "sdt":  # content controls, e.g. a table of contents
                parts.extend(_w_text(q) for q in el.iter(W + "p"))
        notes = []
        for part, label in (("word/footnotes.xml", "Voetnoten"), ("word/endnotes.xml", "Eindnoten")):
            if part not in names:
                continue
            items = []
            for note in ET.fromstring(z.read(part)):
                if note.get(W + "type"):  # separators, not real notes
                    continue
                t = " ".join(_w_text(q) for q in note.iter(W + "p")).strip()
                if t:
                    items.append(f"[{note.get(W + 'id')}] {t}")
            if items:
                notes.append(label + ":\n" + "\n".join(items))
    text = "\n".join(parts)
    if notes:
        text += "\n\n" + "\n\n".join(notes)
    return Extract("text", text, note="docx")


A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def from_pptx(p: Path) -> Extract:
    with zipfile.ZipFile(p) as z:
        slides = [n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        slides.sort(key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        parts = []
        for i, n in enumerate(slides, 1):
            root = ET.fromstring(z.read(n))
            lines = ["".join(t.text or "" for t in para.iter(A + "t")).strip()
                     for para in root.iter(A + "p")]
            lines = [line for line in lines if line]
            if lines:
                parts.append(f"Dia {i}:\n" + "\n".join(lines))
    return Extract("text", "\n\n".join(parts), note=f"pptx, {len(slides)} dia's")


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "WAAR" if v else "ONWAAR"
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time() else v.isoformat(sep=" ", timespec="minutes")
    if isinstance(v, (dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return str(v)
        if v.is_integer() and abs(v) < 1e15:
            return str(int(v))
        return f"{v:.2f}" if abs(v) >= 1 else f"{v:.4g}"
    return str(v).strip()


def _rows_to_text(title: str, rows, max_rows: int) -> str:
    lines, empty_run = [], 0
    for row in rows:
        vals = [_cell(v) for v in row]
        while vals and not vals[-1]:
            vals.pop()
        if not vals:
            empty_run += 1
            if empty_run > 5000:  # sheets that claim a million empty rows
                break
            continue
        empty_run = 0
        lines.append(" | ".join(vals))
        if len(lines) >= max_rows:
            lines.append("[... meer rijen ...]")
            break
    return f"## Blad: {title}\n" + "\n".join(lines) if lines else ""


def from_xlsx(p: Path, max_rows: int = 3000) -> Extract:
    import openpyxl
    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    try:
        parts = [t for ws in wb.worksheets
                 if (t := _rows_to_text(ws.title, ws.iter_rows(values_only=True), max_rows))]
        n = len(wb.worksheets)
    finally:
        wb.close()
    return Extract("text", "\n\n".join(parts), note=f"xlsx, {n} bladen")


def from_xls(p: Path, max_rows: int = 3000) -> Extract:
    import xlrd
    book = xlrd.open_workbook(str(p), on_demand=True)
    try:
        parts = []
        for sh in book.sheets():
            t = _rows_to_text(sh.name, (sh.row_values(r) for r in range(sh.nrows)), max_rows)
            if t:
                parts.append(t)
        n = book.nsheets
    finally:
        book.release_resources()
    return Extract("text", "\n\n".join(parts), note=f"xls, {n} bladen")


def from_textutil(p: Path) -> Extract:
    if not shutil.which("textutil"):
        return Extract("skip", reason=f"{p.suffix.lower()} alleen te lezen op macOS")
    r = subprocess.run(["textutil", "-convert", "txt", "-encoding", "UTF-8", "-stdout", str(p)],
                       capture_output=True, timeout=300)
    if r.returncode != 0:
        return Extract("skip", reason="textutil kon het niet lezen")
    return Extract("text", r.stdout.decode("utf-8", "replace"), note=p.suffix.lower().lstrip("."))


def from_image(p: Path, max_side: int = 1600) -> Extract:
    ext = p.suffix.lower()
    with tempfile.TemporaryDirectory() as tmp:
        source = p
        if ext in (".heic", ".heif"):
            if not shutil.which("sips"):
                return Extract("skip", reason="heic alleen te lezen op macOS")
            source = Path(tmp) / "beeld.jpg"
            r = subprocess.run(["sips", "-s", "format", "jpeg", str(p), "--out", str(source)],
                               capture_output=True, timeout=120)
            if r.returncode != 0:
                return Extract("skip", reason="sips kon de afbeelding niet omzetten")
        try:
            pymupdf = _pymupdf()
            with pymupdf.open(source) as doc:
                page = doc[0]
                scale = min(1.0, max_side / max(page.rect.width, page.rect.height, 1))
                data = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).tobytes("png")
        except Exception:
            if ext not in (".png", ".jpg", ".jpeg") or p.stat().st_size > 10_000_000:
                return Extract("skip", reason="afbeelding niet te openen")
            data = p.read_bytes()
    return Extract("images", "", [data], note="afbeelding")


def _message_to_text(msg, opts, depth: int) -> tuple[str, int]:
    lines = [f"{h}: {msg[h]}" for h in ("Date", "From", "To", "Cc", "Subject") if msg[h]]
    pieces = ["\n".join(lines)]
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is not None:
            body = part.get_content()
            if part.get_content_type() == "text/html":
                body = html_to_text(body)
            pieces.append(body)
    except Exception as e:
        pieces.append(f"[tekst van de mail niet te lezen: {e}]")
    names, extra = [], []
    for att in msg.iter_attachments():
        forwarded = att.get_content_type() == "message/rfc822"
        try:
            name = att.get_filename() or (f"mail '{att.get_content()['Subject']}'" if forwarded else "bijlage")
        except Exception:
            name = "bijlage"
        names.append(name)
        if depth > 0:
            continue
        try:
            if forwarded:
                inner, _ = _message_to_text(att.get_content(), opts, depth + 1)
                extra.append(f"--- DOORGESTUURDE MAIL: {name} ---\n{inner}")
                continue
            ext = Path(name).suffix.lower()
            if ext not in ATTACHMENT_EXT:
                continue
            with tempfile.TemporaryDirectory() as tmp:
                tp = Path(tmp) / ("bijlage" + ext)
                tp.write_bytes(att.get_payload(decode=True) or b"")
                sub = extract(tp, opts)
            if sub.kind == "text" and sub.text.strip():
                extra.append(f"--- BIJLAGE: {name} ---\n{sub.text}")
        except Exception:
            continue
    if names:
        pieces.append("Bijlagen: " + ", ".join(names))
    return "\n\n".join(x for x in pieces + extra if x), len(names)


def from_eml(p: Path, opts) -> Extract:
    data = p.read_bytes()
    if p.suffix.lower() == ".emlx":  # Apple Mail: first line is a byte count
        data = data.split(b"\n", 1)[-1]
    msg = email.message_from_bytes(data, policy=policy.default)
    text, n = _message_to_text(msg, opts, 0)
    return Extract("text", text, note=f"e-mail, {n} bijlagen")


READABLE_EXT = ({".pdf", ".docx", ".docm", ".pptx", ".xlsx", ".xlsm", ".xls", ".eml", ".emlx"}
                | HTML_EXT | TEXT_EXT | TEXTUTIL_EXT | IMAGE_EXT)


def quick_skip_reason(p: Path) -> str | None:
    """Why a file will be skipped, judged from its name alone (None: try to read it)."""
    ext = p.suffix.lower()
    if p.is_dir():
        return f"pakket ({ext})"
    if ext in READABLE_EXT:
        return None
    if ext in AV_EXT:
        return "audio/video"
    if ext in ARCHIVE_EXT:
        return "archief, niet uitgepakt"
    if ext in IWORK_EXT:
        return "iWork-bestand"
    return f"onbekend type ({ext or 'geen extensie'})"


def extract(p: Path, opts) -> Extract:
    ext = p.suffix.lower()
    reason = quick_skip_reason(p)
    if reason:
        return Extract("skip", reason=reason)
    if ext == ".pdf":
        return from_pdf(p, opts.scanpaginas)
    if ext in (".docx", ".docm"):
        return from_docx(p)
    if ext == ".pptx":
        return from_pptx(p)
    if ext in (".xlsx", ".xlsm"):
        return from_xlsx(p)
    if ext == ".xls":
        return from_xls(p)
    if ext in (".eml", ".emlx"):
        return from_eml(p, opts)
    if ext in HTML_EXT:
        return Extract("text", html_to_text(read_text_file(p)), note="html")
    if ext in TEXT_EXT:
        return Extract("text", read_text_file(p), note=ext.lstrip("."))
    if ext in TEXTUTIL_EXT:
        return from_textutil(p)
    return from_image(p)  # the only readable kind left


# --- folder, hashes, storage ------------------------------------------------

def list_files(src: Path, uit: Path) -> list[Path]:
    found = []
    for root, dirs, files in os.walk(src):
        here = Path(root)
        keep = []
        for d in dirs:
            p = here / d
            if d.startswith("."):
                continue
            if p.suffix.lower() in PACKAGE_EXT:
                found.append(p)
                continue
            if p.resolve() == uit:
                continue
            keep.append(d)
        dirs[:] = keep
        for f in files:
            if f.startswith(".") or f.startswith("~$") or f in JUNK_NAMES:
                continue
            found.append(here / f)
    return sorted(found, key=lambda p: p.relative_to(src).as_posix().lower())


def sha256_of(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, "utf-8")
    os.replace(tmp, path)


class HashCache:
    """SHA-256 per relative path, reused while size and mtime stay the same."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.data = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            self.data = {}
        self.dirty = False

    def lookup(self, rel: str, st) -> str | None:
        v = self.data.get(rel)
        if v and v[0] == st.st_size and v[1] == st.st_mtime_ns:
            return v[2]
        return None

    def get(self, rel: str, p: Path, st) -> tuple[str, bool]:
        """(sha256, True if the file is new or changed since the last run)."""
        sha = self.lookup(rel, st)
        if sha is not None:
            return sha, False
        sha = sha256_of(p)
        self.data[rel] = [st.st_size, st.st_mtime_ns, sha]
        self.dirty = True
        return sha, True

    def save(self) -> None:
        if self.dirty:
            write_atomic(self.path, json.dumps(self.data, ensure_ascii=False))
            self.dirty = False


class Store:
    """Summaries in <uit>/inhoud, one .md and one .json per (content, prompt)."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.by_key: dict[tuple, str] = {}
        self.meta: dict[str, dict] = {}
        if folder.is_dir():
            for j in folder.glob("*.json"):
                try:
                    m = json.loads(j.read_text("utf-8"))
                except (OSError, ValueError):
                    continue
                base = j.name[:-len(".json")]
                self.by_key[(m.get("sha256"), m.get("prompt"))] = base
                self.meta[base] = m

    def find(self, sha: str, pid: str) -> str | None:
        return self.by_key.get((sha, pid))

    def add(self, base: str, meta: dict, markdown: str) -> str:
        self.folder.mkdir(parents=True, exist_ok=True)
        if (self.folder / f"{base}.md").exists() or (self.folder / f"{base}.json").exists():
            base += "-" + dt.datetime.now().strftime("%Y%m%d%H%M%S")  # never overwrite
        (self.folder / f"{base}.md").write_text(markdown, "utf-8")
        (self.folder / f"{base}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), "utf-8")
        self.by_key[(meta["sha256"], meta["prompt"])] = base
        self.meta[base] = meta
        return base


def safe_stem(name: str, limit: int = 80) -> str:
    name = unicodedata.normalize("NFC", name)
    out = "".join(c if (c.isalnum() or c in " ._-") else "_" for c in name)
    out = re.sub(r"\s+", " ", out).strip(" ._")[:limit].rstrip(" ._")
    return out or "bestand"


def model_slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9.]+", "-", model).strip("-")


def log_event(uit: Path, **event) -> None:
    event = {"tijd": dt.datetime.now().isoformat(timespec="seconds"), **event}
    with open(uit / "log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


# --- prompt -------------------------------------------------------------------

def load_rubrieken(arg: str | None) -> list[tuple[int, str]]:
    if not arg:
        return []
    p = Path(arg).expanduser()
    if p.is_dir():
        names = [d.name for d in p.iterdir() if d.is_dir() and not d.name.startswith(".")]
    elif p.is_file():
        names = [line.strip() for line in read_text_file(p).splitlines() if line.strip()]
    else:
        sys.exit(f"--rubrieken: {p} bestaat niet")

    def order(n: str):
        m = re.match(r"\s*(\d+)", n)
        return (int(m.group(1)) if m else 10**9, n.lower())

    out, used = [], set()
    for i, name in enumerate(sorted(names, key=order), 1):
        name = unicodedata.normalize("NFC", name)
        m = re.match(r"\s*(\d+)\s*[.):\-]*\s*(.*)$", name)
        num, title = (int(m.group(1)), m.group(2).strip() or name) if m else (i, name)
        if num in used:
            num = max(used) + 1
        used.add(num)
        out.append((num, title))
    return out


def load_achtergrond(arg: str | None) -> str:
    if not arg:
        return ""
    p = Path(arg).expanduser()
    if len(arg) < 1024 and p.is_file():
        return tidy(read_text_file(p))
    return arg.strip()


def build_system(vraag: str | None, rubrieken, achtergrond: str) -> str:
    lines = [
        "Je maakt korte, feitelijke samenvattingen van documenten uit een persoonlijk archief, "
        "zodat iemand later snel ziet wat er in elk stuk staat en welke stukken hij moet openen.",
        "",
        "Regels:",
        "- Schrijf in het Nederlands, zakelijk en kort.",
        "- Gebruik alleen wat in het stuk staat. Vul niets aan en raad niet. Staat iets er niet in, schrijf dan -.",
        "- Neem namen, datums en bedragen precies over zoals ze in het stuk staan.",
        "- Is het een e-mailwisseling, vat dan de hele draad samen en noem de laatste stand.",
        "",
        "Antwoord in precies dit formaat, zonder iets ervoor of erna:",
        "",
        "SOORT: <wat voor stuk: e-mail, brief, contract, notulen, processtuk, spreadsheet, chat, transcript, ...>",
        "DATUM: <datum van het stuk zelf als JJJJ-MM-DD, of ->",
        "VAN: <afzender of opsteller, of ->",
        "AAN: <geadresseerden, of ->",
        "KORT: <een zin van hooguit 25 woorden: waar gaat dit stuk over>",
    ]
    if vraag:
        lines.append("RELEVANT: <ja of nee> - <een korte zin waarom>")
    if rubrieken:
        lines.append("RUBRIEKEN: <nummers uit de rubriekenlijst waar dit stuk bij past, met komma's, of ->")
    lines += [
        "SAMENVATTING:",
        "<3 tot 6 zinnen>",
        "CIJFERS:",
        "- <bedragen, percentages en aantallen, met waar ze over gaan; of ->",
        "PERSONEN:",
        "- <genoemde personen en organisaties, met hun rol; of ->",
    ]
    if vraag:
        lines += ["", f"De vraag bij RELEVANT: {vraag}"]
    if rubrieken:
        lines += ["", "Rubriekenlijst (kies alleen rubrieken waar het stuk echt iets over zegt):"]
        lines += [f"{n}. {t}" for n, t in rubrieken]
    if achtergrond:
        lines += ["", f"Achtergrond bij het archief: {achtergrond}"]
    return "\n".join(lines)


def build_user(rel: str, mtime: float, ex: Extract) -> str:
    lines = [f"Bestand: {rel}",
             f"Bestand laatst gewijzigd: {dt.date.fromtimestamp(mtime).isoformat()} "
             "(niet per se de datum van het stuk)"]
    if ex.kind == "images":
        lines.append(f"Het stuk komt als afbeelding mee ({ex.note}). Lees wat erop staat.")
        if ex.text:
            lines += ["", "Tekst die er al uit te halen was:", ex.text]
        return "\n".join(lines)
    if ex.clipped:
        lines.append("Let op: lang stuk. Je ziet het begin en het eind, het middenstuk is weggelaten.")
    return "\n".join(lines) + "\n\n--- TEKST ---\n" + ex.text + "\n--- EINDE ---"


FIELD_NAMES = ("SOORT", "DATUM", "VAN", "AAN", "KORT", "RELEVANT", "RUBRIEKEN")
LINE_RE = re.compile(r"^[\s*#>\-]*(" + "|".join(FIELD_NAMES) + r")[\s*_]*:[\s*_]*(.*?)[\s*_]*$", re.I)
SECTION_RE = re.compile(r"^[\s*#>\-]*(SAMENVATTING|CIJFERS|PERSONEN)[\s*_]*:", re.I)
EMPTY_VALUES = {"", "-", "–", "—", "n.v.t.", "nvt", "onbekend"}


def clean_answer(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"<\|channel>thought.*?<channel\|>", "", text, flags=re.S)
    m = re.search(r"^[\s*#>\-]*SOORT[\s*_]*:", text, flags=re.M | re.I)
    if m:
        text = text[m.start():]
    return text.strip()


def parse_fields(text: str, rubrieken) -> dict:
    lines = text.splitlines()
    found: dict[str, str] = {}
    for i, line in enumerate(lines):
        m = LINE_RE.match(line)
        if not m:
            continue
        key, value = m.group(1).upper(), m.group(2).strip()
        if not value:  # value on the next line
            for nxt in lines[i + 1:i + 3]:
                if nxt.strip() and not LINE_RE.match(nxt) and not SECTION_RE.match(nxt):
                    value = nxt.strip(" *-\t")
                    break
        found.setdefault(key, value)

    def val(k: str) -> str:
        v = found.get(k, "").strip()
        return "" if v.lower() in EMPTY_VALUES else v

    meta = {k.lower(): val(k) for k in ("SOORT", "DATUM", "VAN", "AAN", "KORT")}
    if "RELEVANT" in found:
        r = val("RELEVANT")
        low = r.lower()
        meta["relevant"] = True if low.startswith("ja") else False if low.startswith("nee") else None
        meta["waarom"] = re.sub(r"^(ja|nee)\b[\s\-–—:,.]*", "", r, flags=re.I).strip()
    if rubrieken:
        valid = {n for n, _ in rubrieken}
        nums: list[int] = []
        for x in re.findall(r"\d+", val("RUBRIEKEN")):
            if int(x) in valid and int(x) not in nums:
                nums.append(int(x))
        meta["rubrieken"] = nums
    return meta


# --- Ollama -------------------------------------------------------------------

class OllamaDown(Exception):
    pass


def normalize_host(h: str) -> str:
    h = h.strip().rstrip("/")
    if "://" not in h:
        h = "http://" + h
    scheme, rest = h.split("://", 1)
    hostport = rest.split("/", 1)[0]
    if hostport.startswith("0.0.0.0"):
        hostport = "127.0.0.1" + hostport[len("0.0.0.0"):]
    if ":" not in hostport.split("]")[-1]:
        hostport += ":11434"
    return f"{scheme}://{hostport}"


class Ollama:
    def __init__(self, host: str, model: str, num_ctx: int):
        self.host = host
        self.model = model
        self.num_ctx = num_ctx
        self.send_think = True  # dropped if the model refuses the think flag

    def _request(self, path: str, payload: dict | None = None, timeout: float = 60):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.host + path, data=data,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def check(self) -> None:
        try:
            tags = self._request("/api/tags", timeout=15)
        except (urllib.error.URLError, OSError) as e:
            sys.exit(f"Ollama niet bereikbaar op {self.host} ({e}). Start de Ollama-app, of: ollama serve")
        names = set()
        for m in tags.get("models", []):
            names.update(x for x in (m.get("name"), m.get("model")) if x)
        if self.model not in names and f"{self.model}:latest" not in names:
            have = ", ".join(sorted(names)) or "geen"
            sys.exit(f"Model {self.model} staat niet in Ollama (wel: {have}). Eerst: ollama pull {self.model}")

    def chat(self, system: str, user: str, images: list) -> tuple[str, dict]:
        msg = {"role": "user", "content": user}
        if images:
            msg["images"] = [base64.b64encode(b).decode("ascii") for b in images]
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, msg],
            "stream": False,
            "keep_alive": "30m",
            "options": {"num_ctx": self.num_ctx, "temperature": 0.2},
        }
        for attempt in range(3):
            if self.send_think:
                payload["think"] = False  # a summary needs no reasoning trace
            else:
                payload.pop("think", None)
            try:
                res = self._request("/api/chat", payload, timeout=3600)
                return (res.get("message") or {}).get("content") or "", res
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                if self.send_think and "think" in body.lower():
                    self.send_think = False
                    continue
                raise RuntimeError(f"Ollama HTTP {e.code}: {body[:300]}")
            except (urllib.error.URLError, OSError) as e:
                reason = getattr(e, "reason", e)
                if isinstance(reason, (ConnectionRefusedError, ConnectionResetError)):
                    if attempt < 2:
                        time.sleep(10)
                        continue
                    raise OllamaDown(str(e))
                raise RuntimeError(f"Ollama: {e}")
        raise OllamaDown("geen antwoord")


# --- index ----------------------------------------------------------------------

def write_index(uit: Path, src: Path, model: str, pid: str, vraag, rubrieken,
                entries: list[dict], store: Store, interrupted: bool) -> None:
    groups: dict[str, list] = {"ok": [], "nog te doen": [], "overgeslagen": [], "fout": []}
    for e in entries:
        groups.setdefault(e["status"], []).append(e)
    md = [
        f"# Samenvattingen: {src.name}",
        "",
        f"- Bron: `{src}`",
        f"- Model: {model} · prompt {pid}",
        f"- Bijgewerkt: {dt.datetime.now():%Y-%m-%d %H:%M}" + (" (onderbroken)" if interrupted else ""),
        f"- Bestanden: {len(entries)} · samengevat {len(groups['ok'])} · nog te doen "
        f"{len(groups['nog te doen'])} · overgeslagen {len(groups['overgeslagen'])} · fout {len(groups['fout'])}",
    ]
    if vraag:
        md.append(f"- R: {vraag}")
    legend = "bestand · datum · soort · waar het over gaat" + (" · R" if vraag else "") \
        + (" · rubrieken" if rubrieken else "") + " → briefje"
    md += ["", f"Per regel: {legend}", "", "## Samengevat"]

    def split(pad: str) -> tuple[str, str]:
        return tuple(pad.rsplit("/", 1)) if "/" in pad else ("", pad)

    current = None
    for e in sorted(groups["ok"], key=lambda e: tuple(x.lower() for x in split(e["pad"]))):
        m = store.meta.get(e["brief"], {})
        folder, name = split(e["pad"])
        if folder != current:
            md += ["", f"### {folder or '(hoofdmap)'}", ""]
            current = folder
        parts = [f"`{name}`", m.get("datum") or "-", m.get("soort") or "-", m.get("kort") or "-"]
        if vraag:
            r = m.get("relevant")
            parts.append("R: " + ("ja" if r is True else "nee" if r is False else "?"))
        if rubrieken and m.get("rubrieken"):
            parts.append(" ".join(f"#{n}" for n in m["rubrieken"]))
        md.append("- " + " · ".join(parts) + f" → [briefje](<inhoud/{e['brief']}.md>)")
    for status, title in (("nog te doen", "Nog niet gedaan"), ("overgeslagen", "Overgeslagen"), ("fout", "Fout")):
        if groups.get(status):
            md += ["", f"## {title}", ""]
            md += [f"- `{e['pad']}`" + (f" · {e['reden']}" if e.get("reden") else "") for e in groups[status]]
    if rubrieken:
        md += ["", "## Rubrieken", ""] + [f"{n}. {t}" for n, t in rubrieken]
    write_atomic(uit / "INDEX.md", "\n".join(md) + "\n")

    rows = []
    for e in entries:
        row = {"pad": e["pad"], "status": e["status"]}
        if e["status"] == "ok":
            m = store.meta.get(e["brief"], {})
            for k in ("datum", "soort", "van", "aan", "kort", "relevant", "waarom", "rubrieken",
                      "gelezen", "ingekort"):
                if k in m:
                    row[k] = m[k]
            row["briefje"] = f"inhoud/{e['brief']}.md"
        elif e.get("reden"):
            row["reden"] = e["reden"]
        rows.append(json.dumps(row, ensure_ascii=False))
    write_atomic(uit / "index.jsonl", "\n".join(rows) + "\n")


# --- main -----------------------------------------------------------------------

def read_for_model(p: Path, args) -> Extract:
    ex = extract(p, args)
    if ex.kind == "text":
        ex.text = tidy(ex.text)
        if not ex.text:
            return Extract("skip", reason="geen tekst gevonden")
        ex.text, ex.clipped = clip(ex.text, args.max_tekens)
    elif ex.kind == "images" and ex.text:
        ex.text, _ = clip(ex.text, args.max_tekens // 4)
    return ex


def dry_run(src: Path, files: list[Path], args) -> None:
    n, w = len(files), len(str(len(files)))
    counts = {"tekst": 0, "afbeelding": 0, "overgeslagen": 0, "fout": 0}
    chars = 0
    for i, p in enumerate(files, 1):
        rel = p.relative_to(src).as_posix()
        try:
            ex = read_for_model(p, args)
        except Exception as e:
            counts["fout"] += 1
            print(f"[{i:>{w}}/{n}] {rel} · fout: {e}")
            continue
        if ex.kind == "text":
            counts["tekst"] += 1
            chars += len(ex.text)
            print(f"[{i:>{w}}/{n}] {rel} · {ex.note} · {nl_number(len(ex.text))} tekens"
                  + (" (ingekort)" if ex.clipped else ""))
        elif ex.kind == "images":
            counts["afbeelding"] += 1
            print(f"[{i:>{w}}/{n}] {rel} · {ex.note}")
        else:
            counts["overgeslagen"] += 1
            print(f"[{i:>{w}}/{n}] {rel} · overgeslagen: {ex.reason}")
    print(f"\n{n} bestanden: {counts['tekst']} met tekst (± {nl_number(chars // 4)} tokens), "
          f"{counts['afbeelding']} als afbeelding, {counts['overgeslagen']} overgeslagen, {counts['fout']} fout")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Vat alle documenten in een map samen met een lokaal model (Ollama). "
                    "De map zelf wordt alleen gelezen.")
    ap.add_argument("map", help="de map met documenten")
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"Ollama-model (standaard {DEFAULT_MODEL})")
    ap.add_argument("--uit", help=f"waar de samenvattingen heen gaan (standaard {DEFAULT_ROOT}/<map>/<model>)")
    ap.add_argument("--vraag", help="extra vraag per stuk; het antwoord staat als R: ja/nee in de index")
    ap.add_argument("--rubrieken", help="map met genummerde submappen, of tekstbestand met een rubriek per regel")
    ap.add_argument("--achtergrond", help="een regel context voor het model, of een pad naar een tekstbestand")
    ap.add_argument("--max", type=int, default=0, help="stop na zoveel nieuwe samenvattingen (0 = alles)")
    ap.add_argument("--alleen-lezen", action="store_true",
                    help="alleen tekst uit de bestanden halen en tellen: geen model, er wordt niets geschreven")
    ap.add_argument("--ctx", type=int, default=32768, help="contextlengte in tokens (standaard 32768)")
    ap.add_argument("--max-tekens", type=int, default=80000,
                    help="langere stukken gaan mee als begin en eind (standaard 80000 tekens)")
    ap.add_argument("--scanpaginas", type=int, default=4,
                    help="zoveel pagina's van een scan gaan als afbeelding mee (standaard 4)")
    ap.add_argument("--host", default=os.environ.get("OLLAMA_HOST", "http://localhost:11434"))
    args = ap.parse_args()

    src = Path(args.map).expanduser().resolve()
    if not src.is_dir():
        sys.exit(f"Geen map: {src}")
    uit = (Path(args.uit).expanduser() if args.uit
           else Path(DEFAULT_ROOT).expanduser() / src.name / model_slug(args.model)).resolve()
    if uit == src or src in uit.parents:
        sys.exit("De uitvoer mag niet in de bronmap staan: die wordt alleen gelezen.")
    rubrieken = load_rubrieken(args.rubrieken)
    achtergrond = load_achtergrond(args.achtergrond)
    system = build_system(args.vraag, rubrieken, achtergrond)
    pid = hashlib.sha256((PROMPT_VERSION + "\n" + system).encode("utf-8")).hexdigest()[:6]
    files = list_files(src, uit)
    if args.alleen_lezen:
        dry_run(src, files, args)
        return

    client = Ollama(normalize_host(args.host), args.model, args.ctx)
    client.check()
    (uit / "inhoud").mkdir(parents=True, exist_ok=True)
    hashes = HashCache(uit / "hashes.json")
    store = Store(uit / "inhoud")
    log_event(uit, gebeurtenis="start", bron=str(src), model=args.model, prompt=pid,
              vraag=args.vraag, rubrieken=len(rubrieken), achtergrond=achtergrond, bestanden=len(files))
    print(f"{len(files)} bestanden in {src}\nnaar {uit}\nmodel {args.model} · prompt {pid}\n")

    entries: list[dict] = []
    new = 0
    llm_seconds = 0.0
    interrupted = False
    n, w = len(files), len(str(len(files)))

    def finish_without_work(p: Path) -> dict:
        """Status for a file we do not process now, from the hash cache only."""
        rel = p.relative_to(src).as_posix()
        reason = quick_skip_reason(p)
        if reason:
            return {"pad": rel, "status": "overgeslagen", "reden": reason}
        try:
            sha = hashes.lookup(rel, p.stat())
        except OSError:
            sha = None
        base = store.find(sha, pid) if sha else None
        return {"pad": rel, "status": "ok", "brief": base} if base else {"pad": rel, "status": "nog te doen"}

    i = 0
    try:
        for i, p in enumerate(files, 1):
            rel = p.relative_to(src).as_posix()
            reason = quick_skip_reason(p)
            if reason:
                entries.append({"pad": rel, "status": "overgeslagen", "reden": reason})
                continue
            try:
                st = p.stat()
                sha, fresh = hashes.get(rel, p, st)
            except OSError as e:
                entries.append({"pad": rel, "status": "fout", "reden": f"niet te lezen: {e}"})
                continue
            base = store.find(sha, pid)
            if base:
                entries.append({"pad": rel, "status": "ok", "brief": base})
                continue
            if args.max and new >= args.max:
                entries.append({"pad": rel, "status": "nog te doen"})
                continue
            try:
                ex = read_for_model(p, args)
            except Exception as e:
                entries.append({"pad": rel, "status": "fout", "reden": f"kon niet lezen: {e}"})
                log_event(uit, pad=rel, sha256=sha, actie="fout", reden=f"kon niet lezen: {e}")
                print(f"[{i:>{w}}/{n}] {rel} · fout bij lezen: {e}")
                continue
            if ex.kind == "skip":
                entries.append({"pad": rel, "status": "overgeslagen", "reden": ex.reason})
                if fresh:  # unchanged files were logged when first seen
                    log_event(uit, pad=rel, sha256=sha, actie="overgeslagen", reden=ex.reason)
                continue

            t0 = time.time()
            try:
                answer, res = client.chat(system, build_user(rel, st.st_mtime, ex), ex.images)
            except RuntimeError as e:
                entries.append({"pad": rel, "status": "fout", "reden": str(e)})
                log_event(uit, pad=rel, sha256=sha, actie="fout", reden=str(e))
                print(f"[{i:>{w}}/{n}] {rel} · fout: {e}")
                continue
            secs = time.time() - t0
            answer = clean_answer(answer)
            if not answer:
                entries.append({"pad": rel, "status": "fout", "reden": "leeg antwoord van het model"})
                log_event(uit, pad=rel, sha256=sha, actie="fout", reden="leeg antwoord")
                continue

            meta = parse_fields(answer, rubrieken)
            meta.update({
                "pad": rel, "sha256": sha, "prompt": pid, "model": args.model,
                "gelezen": ex.note, "ingekort": ex.clipped, "seconden": round(secs, 1),
                "tokens_in": res.get("prompt_eval_count"), "tokens_uit": res.get("eval_count"),
                "tijd": dt.datetime.now().isoformat(timespec="seconds"),
            })
            markdown = "\n".join([
                f"# {rel}", "",
                f"- Bron: `{p}`",
                f"- Gelezen: {ex.note}" + (" (ingekort: begin en eind)" if ex.clipped else ""),
                f"- Model: {args.model} · prompt {pid} · {dt.datetime.now():%Y-%m-%d %H:%M} · {secs:.0f} s",
                f"- SHA-256: `{sha}`",
                "", answer, "",
            ])
            base = store.add(f"{safe_stem(p.stem)} - {sha[:10]}-{pid}", meta, markdown)
            entries.append({"pad": rel, "status": "ok", "brief": base})
            log_event(uit, pad=rel, sha256=sha, actie="samengevat", seconden=round(secs, 1),
                      gelezen=ex.note, brief=base)
            new += 1
            llm_seconds += secs
            eta = llm_seconds / new * (n - i) / 60
            print(f"[{i:>{w}}/{n}] {rel} · {ex.note} · {secs:.0f} s · "
                  f"{meta.get('soort') or '-'} · {meta.get('datum') or '-'} · {meta.get('kort') or '-'}"
                  + (f"  (nog hooguit ~{eta:.0f} min)" if n - i else ""))
            if new % 20 == 0:
                hashes.save()
                write_index(uit, src, args.model, pid, args.vraag, rubrieken,
                            entries + [finish_without_work(q) for q in files[i:]], store, False)
    except KeyboardInterrupt:
        interrupted = True
        print("\nGestopt. Wat klaar is, blijft bewaard; een volgende run gaat verder.")
    except OllamaDown as e:
        interrupted = True
        print(f"\nOllama reageert niet meer ({e}). Wat klaar is, blijft bewaard.")
    if interrupted:
        done = {e["pad"] for e in entries}
        entries += [finish_without_work(q) for q in files if q.relative_to(src).as_posix() not in done]

    hashes.save()
    write_index(uit, src, args.model, pid, args.vraag, rubrieken, entries, store, interrupted)
    count = {s: sum(1 for e in entries if e["status"] == s) for s in ("ok", "nog te doen", "overgeslagen", "fout")}
    log_event(uit, gebeurtenis="einde", nieuw=new, klaar=count["ok"], nog_te_doen=count["nog te doen"],
              overgeslagen=count["overgeslagen"], fout=count["fout"], onderbroken=interrupted,
              seconden_model=round(llm_seconds))
    print(f"\nNieuw {new} · klaar {count['ok']} van {n} · nog te doen {count['nog te doen']} · "
          f"overgeslagen {count['overgeslagen']} · fout {count['fout']}")
    print(f"Index: {uit / 'INDEX.md'}")
    if interrupted:
        sys.exit(130)


if __name__ == "__main__":
    main()
