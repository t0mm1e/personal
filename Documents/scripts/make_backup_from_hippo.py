#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests", "yt-dlp"]
# ///
#
# Conversation:
# https://claude.ai/chat/a196aefd-b7ea-3aef-a493-78fdc908ec09

"""Download every video in a Hippo Video library, one at a time.

Hippo's Download button asks /video/download/<id> for a signed S3 link that
works for one hour, so a list of links would go stale halfway. This script asks
for a fresh link right before each video instead.

It signs in with the Hippo cookies from your own Chrome, read by yt-dlp's
cookie reader. macOS asks for access to "Chrome Safe Storage" for that. The
cookies stay in memory, go to hippovideo.io only and are never written down.

What ends up in the folder (default ~/Movies/Hippo):

  2026-12-21 13.23 - New Recording 27750497.mp4   import date, title, Hippo id
  2026-12-21 17.05 - library.json                 all Hippo knows, one per run
  log.txt                                         append-only

Nothing is deleted or overwritten. A rerun skips what is complete and resumes
the .crdownload file it was working on, so Ctrl-C is always fine.

Usage:
  uv run make_backup_from_hippo.py --max 3               # try three first
  uv run make_backup_from_hippo.py                       # everything
  uv run make_backup_from_hippo.py --list                # what is still missing
  uv run make_backup_from_hippo.py /Volumes/Disk/Hippo   # another folder
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

import requests
from yt_dlp.cookies import extract_cookies_from_browser

SITE = "https://www.hippovideo.io"
DEFAULT_DEST = "~/Movies/Hippo"
WAITS = (30, 120, 600, 1800)  # seconds before each new try when a server pushes back
SPARE = 5_000_000_000         # bytes to leave free on the disk
CHUNK = 1 << 20
PART = ".crdownload"          # unfinished, named like Chrome's: the rclone scripts already skip those

LOG: Path | None = None


class Stop(Exception):
    """Ends the run, with the reason as its text."""


class Refused(Exception):
    """This one video cannot be had now; the run goes on with the next."""


def say(text: str) -> None:
    print(text, flush=True)
    if LOG:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}  {text}\n")


def hippo_session(browser: str, profile: str | None) -> requests.Session:
    try:
        jar = extract_cookies_from_browser(browser, profile)
    except (OSError, ValueError) as e:
        raise Stop(f"Cannot read the cookies of {browser}: {e}") from None
    session = requests.Session()
    session.headers["User-Agent"] = "Mozilla/5.0 (Macintosh) make_backup_from_hippo"
    for cookie in jar:
        if ("." + cookie.domain.lstrip(".")).endswith(".hippovideo.io"):
            session.cookies.set_cookie(cookie)
    if not len(session.cookies):
        raise Stop(f"No readable Hippo cookies in {browser}. Sign in at {SITE} there, "
                   "and allow access to its Safe Storage when macOS asks.")
    return session


def ask(session: requests.Session, path: str) -> dict:
    """Get a JSON answer from Hippo; wait when it is busy, stop when signed out."""
    for wait in (*WAITS, None):
        try:
            r = session.get(SITE + path, timeout=60)
        except requests.RequestException as e:
            problem = type(e).__name__
        else:
            if "/users/sign_in" in r.url:
                raise Stop(f"Hippo wants a new sign-in. Open {SITE} in your browser, sign in, then try again.")
            if r.ok:
                try:
                    return r.json()
                except ValueError:
                    problem = "an answer that is not JSON"
            elif r.status_code == 429 or r.status_code >= 500:
                problem = f"HTTP {r.status_code}"
            else:
                raise Refused(f"Hippo says HTTP {r.status_code}")
        if wait is None:
            raise Refused(f"Hippo keeps giving {problem}")
        say(f"  Hippo gives {problem}, trying again in {wait} s")
        time.sleep(wait)
    raise AssertionError("unreachable")


def library(session: requests.Session) -> list[dict]:
    """Every video in the library, newest first."""
    videos: dict[int, dict] = {}
    offset, total = 0, 1
    while offset < total:
        page = ask(session, f"/video/all_videos/{offset}?show_direct_thumbnail=true")
        total = page["num_videos"]
        if not page["libraries"]:
            break
        videos.update((v["id"], v) for v in page["libraries"])
        offset += len(page["libraries"])
    if len(videos) != total:
        say(f"Note: Hippo counts {total} videos but listed {len(videos)}. Run this again to be sure.")
    return list(videos.values())


def imported(video: dict) -> dt.datetime:
    # sortby_date ends in Z but is local time: 12:23 UTC is written as 13:23Z.
    return dt.datetime.fromisoformat(video["sortby_date"][:19])


def file_name(video: dict) -> str:
    title = " ".join(re.sub(r"[^\w.-]+", " ", video.get("title") or "").split())[:80].strip(" .")
    return f"{imported(video):%Y-%m-%d %H.%M} - {title or 'untitled'} {video['id']}.mp4"


def ids_present(dest: Path) -> set[int]:
    # By id, so a video that was renamed at Hippo is not downloaded twice.
    names = (re.search(r" (\d+)\.mp4$", p.name) for p in dest.iterdir())
    return {int(m[1]) for m in names if m}


def remote_size(url: str) -> int:
    with requests.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=60) as r:
        r.raise_for_status()
        return int(r.headers["Content-Range"].rsplit("/", 1)[1])


def fetch(session: requests.Session, video: dict, dest: Path) -> int:
    """Download one video and return its size. Only a complete file gets the .mp4 name."""
    final = dest / file_name(video)
    part = dest / f"{final.name}{PART}"
    for wait in (*WAITS, None):
        url = ask(session, f"/video/download/{video['id']}").get("signed_url")
        if not url:
            raise Refused("Hippo gives no download link")
        try:
            total = remote_size(url)
            have = part.stat().st_size if part.exists() else 0
            if have > total:
                part.rename(dest / f"{final.name}.wrong_{dt.datetime.now():%Y%m%d%H%M%S}{PART}")
                have = 0
            if shutil.disk_usage(dest).free < total - have + SPARE:
                raise Stop(f"Disk almost full: the next video is {total / 1e9:.1f} GB.")
            if have < total:
                headers = {"Range": f"bytes={have}-"}
                with requests.get(url, headers=headers, stream=True, timeout=(30, 120)) as r:
                    r.raise_for_status()
                    if r.status_code != 206:
                        raise Refused("the storage server ignores resume requests")
                    with part.open("ab") as f:
                        for chunk in r.iter_content(CHUNK):
                            f.write(chunk)
                            have += len(chunk)
                            if sys.stdout.isatty():
                                print(f"\r  {have / total:4.0%} of {total / 1e6:.0f} MB ", end="", flush=True)
                if sys.stdout.isatty():
                    print("\r", end="")
            if part.stat().st_size == total:
                stamp = imported(video).timestamp()
                os.utime(part, (stamp, stamp))
                part.rename(final)
                return total
            problem = "The connection closed early"
        except requests.HTTPError as e:
            if e.response.status_code == 404:
                raise Refused("the file is gone from Hippo's storage") from None
            problem = f"The storage server says HTTP {e.response.status_code}"
        except requests.RequestException as e:
            problem = f"The download broke off ({type(e).__name__})"
        if wait is None:
            raise Refused(problem)
        say(f"  {problem}, resuming in {wait} s")
        time.sleep(wait)
    raise AssertionError("unreachable")


def run(args: argparse.Namespace) -> int:
    global LOG
    dest = Path(args.dest).expanduser()
    session = hippo_session(args.browser, args.profile)

    if args.list:
        videos = library(session)
        present = ids_present(dest) if dest.is_dir() else set()
        todo = [v for v in videos if v["id"] not in present]
        for v in todo:
            print(f"{v['duration']:>12}  {file_name(v)}")
        print(f"{len(videos)} videos at Hippo, {len(todo)} not in {dest}")
        return 0

    dest.mkdir(parents=True, exist_ok=True)
    lock = (dest / ".lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise Stop(f"Another run is already busy in {dest}.") from None
    except OSError:
        pass  # some network shares have no locks

    LOG = dest / "log.txt"
    videos = library(session)
    snapshot = dest / f"{dt.datetime.now():%Y-%m-%d %H.%M} - library.json"
    if not snapshot.exists():
        snapshot.write_text(json.dumps(videos, ensure_ascii=False, indent=1), encoding="utf-8")

    present = ids_present(dest)
    todo = [v for v in videos if v["id"] not in present]
    say(f"{len(videos)} videos at Hippo, {len(todo)} to go, into {dest}")
    if args.max is not None:
        todo = todo[: args.max]

    done, failed, in_a_row = 0, [], 0
    try:
        for n, video in enumerate(todo, 1):
            say(f"[{n}/{len(todo)}] {file_name(video)}  ({video['duration']})")
            try:
                size = fetch(session, video, dest)
            except Refused as e:
                say(f"  Skipped: {e}")
                failed.append(str(video["id"]))
                in_a_row += 1
                if in_a_row == 3:
                    raise Stop("Three in a row did not work, so the rest waits for a next run.") from None
            else:
                say(f"  Done, {size / 1e6:.1f} MB")
                done += 1
                in_a_row = 0
            if n < len(todo):
                time.sleep(args.pause)
    finally:
        say(f"{done} downloaded, {len(failed)} skipped{': ' + ' '.join(failed) if failed else ''}")
    return 1 if failed else 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("dest", nargs="?", default=DEFAULT_DEST, help=f"folder for the videos (default {DEFAULT_DEST})")
    p.add_argument("--list", action="store_true", help="only show what is still missing")
    p.add_argument("--max", type=int, metavar="N", help="download at most N videos this run")
    p.add_argument("--pause", type=float, default=3, metavar="S", help="seconds between videos (default 3)")
    p.add_argument("--browser", default="chrome", help="browser you are signed in with (default chrome)")
    p.add_argument("--profile", help='browser profile, e.g. "Profile 1" (default: the one used last)')
    args = p.parse_args()
    try:
        return run(args)
    except Stop as e:
        say(f"Stopped. {e}")
        return 1
    except KeyboardInterrupt:
        say("Stopped by hand. Run it again to go on where it was.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
