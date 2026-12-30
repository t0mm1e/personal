#!/usr/bin/python3
"""move_mic_pro: move the recordings of a MIC PRO to GREENSTORAGE when it is plugged in, and eject it.

https://claude.ai/chat/7de6cb58-508a-3a7d-bfad-8ef4f34919ce

This does what Carbon Copy Cloner and clear_MIC_PRO.sh do together, with rclone move. For every recording, that

  1. writes to GREENSTORAGE under a temporary name, <name>.<eight characters>.partial
  2. lets GREENSTORAGE calculate the MD5 of what it has, and compares that with what came from the microphone
  3. only then gives the file its own name, and removes the recording from the microphone

So what has its own name on GREENSTORAGE is whole. What is there already is never changed: with the same MD5 the
recording may go from the microphone, otherwise both stay, and a window says so.

It goes over SFTP, so it makes no difference which shares are mounted, or what macOS calls them.

launchd starts this on every mount (nl.t0mm1e.move-mic-pro.plist), through "Move MIC PRO.app": macOS gives access to an
app, and not to a bare script from launchd. make_app.sh builds that app. The first time macOS asks two things, whether
it may use removable disks and whether it may use the local network. Both are in System Settings, Privacy & Security.
What happened is in a mail for every microphone, and in ~/Library/Logs/move-mic-pro.log. "no route to host" there, while
GREENSTORAGE is on, means that the local network is not allowed.

usage:  move_mic_pro.py              every microphone that is plugged in
        move_mic_pro.py --dry-run    only say what would happen
        move_mic_pro.py --test       show the window and send a mail

mail:   goes to yourself, through Gmail. That needs an app password (https://myaccount.google.com/apppasswords) in the
        keychain. The next line asks for it, type it without the spaces. Without it there is no mail, the rest works.
        security add-generic-password -U -s nl.t0mm1e.move-mic-pro -a <your address> -w
on:     first switch off the MIC PRO tasks in Carbon Copy Cloner, then
        cp ~/Projects/move_mic_pro/nl.t0mm1e.move-mic-pro.plist ~/Library/LaunchAgents/
        launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/nl.t0mm1e.move-mic-pro.plist
off:    launchctl bootout gui/$(id -u)/nl.t0mm1e.move-mic-pro
        launchctl disable gui/$(id -u)/nl.t0mm1e.move-mic-pro    # and keep it off after the next login
"""
import json
import os
import re
import smtplib
import ssl
import subprocess
import sys
import time
from email.message import EmailMessage
from pathlib import Path

LABEL = "nl.t0mm1e.move-mic-pro"
VOLUMES = Path("/Volumes")
TARGET = "greenstorage:/home/MIC PRO"
RCLONE = [
    "/usr/local/bin/rclone", "move",
    "--checksum",  # a recording that is there already has to have the same MD5, not just the same size and time
    "--immutable",  # and is never overwritten
    "--sftp-path-override", "/home/t0mm1e/MIC PRO",  # TARGET as the shell of the NAS sees it, for the md5sum there
    # left to itself, rclone only compares sizes if it finds no md5sum on the NAS, and every half hour is the same size
    "--sftp-shell-type", "unix", "--sftp-md5sum-command", "md5sum",
    "--sftp-known-hosts-file", str(Path.home() / ".ssh/known_hosts"),
    "--no-traverse",  # do not list the thousands of recordings that are there
    "--exclude", ".*", "--exclude", ".*/**", "--exclude", "/System Volume Information/**",
    "--transfers", "1", "--order-by", "name",
    "--contimeout", "10s", "--retries", "2",
    "--log-level", "INFO", "--stats", "0", "--stats-one-line",
]
JOURNAL = Path.home() / "Library/Logs/move-mic-pro.log"


def write(text):
    with open(JOURNAL, "a", encoding="utf-8") as f:
        f.write(text)
    if sys.stdout.isatty():
        print(text, end="")


def journal(text):
    write(f"{time.strftime('%Y-%m-%d %H.%M.%S')} {text}\n")


def hide(name):
    subprocess.run(["/usr/bin/pkill", "-f", f"{LABEL}[.]popup[.]{name}$"])


def warn(name, text):
    """The window of watch_audio_hijack: it does not take the focus, and also shows during Do Not Disturb.

    Says whether this is news. It is not when the window is still there, with the same text.
    """
    tag = f"{LABEL}.popup.{name}"
    running = subprocess.run(["/bin/ps", "-axwwo", "command"], stdout=subprocess.PIPE).stdout.decode(errors="replace")
    if f"{text} {tag}" in running:
        return False
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "watch_audio_hijack"))
    from watch_audio_hijack import POPUP
    hide(name)
    command = ["/usr/bin/osascript", "-l", "JavaScript", "-e", POPUP, name, text, tag]
    quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # in a session of its own, because launchd ends whatever a job leaves behind
    subprocess.Popen(command, start_new_session=True, **quiet)
    return True


def mail(subject, text):
    """To yourself. The address and the app password are in the keychain, and not in here."""
    find = ["/usr/bin/security", "find-generic-password", "-s", LABEL]
    item = subprocess.run(find, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode(errors="replace")
    address = re.search(r'"acct"<blob>="(.+)"', item)
    if not address:
        return journal("geen mail: er staat geen app-wachtwoord in de sleutelhanger")
    password = subprocess.run([*find, "-w"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode()
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, address[1], address[1]
    message.set_content(text)
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", timeout=30, context=ssl.create_default_context()) as gmail:
            gmail.login(address[1], password.strip().replace(" ", ""))
            gmail.send_message(message)
    except OSError as error:  # that includes everything smtplib can say
        return journal(f"geen mail: {error}")
    journal("gemaild")


def microphones():
    """The mount points. All microphones have the same name, so macOS puts a number after the second and third."""
    found = [path for path in VOLUMES.glob("MIC PRO*") if re.fullmatch(r"MIC PRO( \d+)?", path.name)]
    return sorted(path for path in found if os.path.ismount(path))


def letter(path):
    """What tells the microphones apart: a letter in the serial number. Without .dev_info.json it is not one."""
    return json.loads((path / ".dev_info.json").read_text())["sn"][8]


def recordings(path):
    """What there is to move, as {name: size}, without hidden files and what Windows leaves behind."""
    found = {}
    for folder, folders, names in os.walk(path):
        folders[:] = [name for name in folders if name[0] != "." and name != "System Volume Information"]
        for file in (os.path.join(folder, name) for name in names if name[0] != "."):
            found[os.path.relpath(file, path)] = os.path.getsize(file)
    return found


def move(path, *options):
    """Runs rclone and writes down what it says. Returns the names of what was moved, and the errors."""
    moved, errors = set(), []
    command = [*RCLONE, *options, str(path), TARGET]
    with subprocess.Popen(command, stderr=subprocess.PIPE, encoding="utf-8", errors="replace") as rclone:
        for line in rclone.stderr:
            write(line)
            moved.update(re.findall(r"INFO *: (.+): Deleted$", line))
            errors += re.findall(r"(?:ERROR|CRITICAL) *: (.+)", line)
    if rclone.returncode == 0:
        errors = []  # what went wrong at first, went well after all
    elif not errors:
        errors = [f"rclone stopte met code {rclone.returncode}"]
    return moved, errors


def count(names):
    return f"{len(names)} opname{'s' * (len(names) != 1)}"


def amount(size):
    return (f"{size / 1e9:.2f} GB" if size >= 1e9 else f"{size / 1e6:.1f} MB").replace(".", ",")


def explain(errors):
    """What went wrong, short enough for the window."""
    different = {line.split(": ")[0] for line in errors if "exist but do not match" in line}
    if different:
        return f"Van {count(different)} staat al iets anders op GREENSTORAGE. Er is niets overschreven of gewist."
    return f"Verplaatsen lukt niet: {errors[0].split(': ')[-1][:50]}. De rest staat nog op de mic."


def eject(path):
    for _ in range(6):
        if subprocess.run(["/usr/sbin/diskutil", "eject", str(path)], capture_output=True).returncode == 0:
            return True
        time.sleep(5)  # something is still looking at it, Spotlight for example
    return not os.path.ismount(path)


def report(name, found, moved, began, problem):
    """The mail about one microphone, as (subject, text). Without a problem, all that was on it has been moved."""
    def lines(files):
        return "\n".join(f"{file}  {amount(found[file])}" for file in sorted(files))
    moved, left = found.keys() & moved, found.keys() - moved
    minutes, seconds = divmod(round(time.time() - began), 60)
    total = f"{count(moved)}, {amount(sum(found[file] for file in moved))}"
    if problem:
        subject = f"⚠️ {name}: {problem}"
    else:
        subject = f"✅ {name}: {f'{total} in {minutes}:{seconds:02d}' if found else 'was al leeg'}"
    parts = [
        problem or "Alles staat op GREENSTORAGE. De mic is leeg en kan eraf.",
        f"Begonnen: {time.strftime('%Y-%m-%d %H.%M.%S', time.localtime(began))}\n"
        f"Duur: {minutes}:{seconds:02d}\n"
        f"Verplaatst: {total}",
        lines(moved),
    ]
    if left:
        parts += [f"Nog op de mic: {count(left)}", lines(left)]
    return subject, "\n\n".join(part for part in parts if part) + "\n"


def handle(path, *options):
    """Empties and ejects one microphone, and mails what happened."""
    try:
        name, found = f"MIC PRO {letter(path)}", recordings(path)
    except PermissionError:
        problem = "macOS laat me niet bij de mic. Geef Move MIC PRO toegang bij Privacy en beveiliging."
        journal(f"{path.name}: {problem}")
        return warn(path.name, problem)
    except (OSError, ValueError, LookupError):
        return journal(f"{path} is geen MIC PRO, of is al weg")
    began = time.time()
    journal(f"{name}: {count(found)}, {amount(sum(found.values()))}")
    moved, errors = move(path, *options)
    if options:
        return
    problem = None
    if not os.path.ismount(path):
        if found.keys() - moved:
            problem = "Losgehaald tijdens het verplaatsen. De rest komt de volgende keer."
    elif errors:
        problem = explain(errors)
    elif found.keys() - moved:
        problem = "Niet alles is verplaatst. In de mail staat wat er nog op de mic zit."
    elif not eject(path):
        problem = "Alles staat op GREENSTORAGE, maar uitwerpen lukt niet."
    subject, text = report(name, found, moved, began, problem)
    journal(subject)
    if not problem:
        hide(name)
    elif os.path.ismount(path) and not warn(name, problem):
        return  # the window still says so, and a second mail would be no news either
    mail(subject, text)


def main():
    if "--test" in sys.argv:
        warn("Test van move_mic_pro", "Er is niets aan de hand, je mag me wegklikken.")
        return mail("✅ Test van move_mic_pro", "Er is niets aan de hand. Zo komt straks het bericht over elke mic binnen.")
    options = ["--dry-run"] if "--dry-run" in sys.argv else []
    subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])  # no sleep halfway
    left = set()  # still plugged in after their turn
    # launchd does nothing with a mount that comes during a run, so look again after every microphone
    while waiting := [path for path in microphones() if path not in left]:
        handle(waiting[0], *options)
        if os.path.ismount(waiting[0]):
            left.add(waiting[0])


if __name__ == "__main__":
    main()
