#!/usr/bin/python3
"""Tests for move_mic_pro.py, with FAT32 disk images as microphones and rclone serve sftp as GREENSTORAGE.

https://claude.ai/chat/7de6cb58-508a-3a7d-bfad-8ef4f34919ce

usage:  test_move_mic_pro.py

It does not touch GREENSTORAGE, or a microphone that is plugged in.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
import move_mic_pro as m

RCLONE = m.RCLONE[0]
OPTIONS = list(m.RCLONE)
MAIL, MOVE = m.mail, m.move


def hdiutil(*arguments):
    subprocess.run(["/usr/bin/hdiutil", arguments[0], "-quiet", *map(str, arguments[1:])], check=True)


class Test(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.nas = self.base / "nas/MIC PRO"
        self.nas.mkdir(parents=True)
        with socket.create_server(("127.0.0.1", 0)) as free:
            self.port = free.getsockname()[1]
        self.start_nas()
        self.set_target("md5sum")
        self.warnings, self.mails = [], []
        m.warn = lambda name, text: self.warnings.append(f"{name}: {text}") or True
        m.hide = lambda name: None
        m.mail = lambda subject, text: self.mails.append((subject, text))
        m.move = MOVE
        m.VOLUMES, m.JOURNAL, m.RCLONE = self.base / "Volumes", self.base / "log", list(OPTIONS)
        m.PATIENCE = []

    def start_nas(self):
        command = [RCLONE, "serve", "sftp", self.nas.parent, "--addr", f"127.0.0.1:{self.port}", "--user", "u"]
        quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.server = subprocess.Popen([*map(str, command), "--pass", "p"], **quiet)
        self.addCleanup(self.stop_nas, self.server)
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            time.sleep(0.1)

    def stop_nas(self, server):
        server.kill()
        server.wait()

    def set_target(self, md5sum):
        """What stands in the connection string goes before the options, so those stay as they are."""
        password = subprocess.run([RCLONE, "obscure", "p"], stdout=subprocess.PIPE).stdout.decode().strip()
        login = f"host=127.0.0.1,port={self.port},user=u,pass={password},known_hosts_file=none"
        m.TARGET = f":sftp,{login},md5sum_command={md5sum},path_override=/MIC PRO:/MIC PRO"

    def plug_in(self, letter="T", volume="MIC PRO"):
        image, path = self.base / f"{letter}.sparseimage", m.VOLUMES / volume
        path.mkdir(parents=True, exist_ok=True)
        if not image.exists():
            kind = ["-size", "1g", "-type", "SPARSE", "-layout", "NONE", "-fs", "MS-DOS FAT32"]
            hdiutil("create", *kind, "-volname", f"TEST {letter}", image)
        hdiutil("attach", "-nobrowse", "-mountpoint", path, image)
        self.addCleanup(lambda: os.path.ismount(path) and hdiutil("detach", "-force", path))
        (path / ".dev_info.json").write_text('{"sn":"BZEA3ABC%s37TST","devicetype":"test"}' % letter)
        return path

    def record(self, path, day, *megabytes):
        """Recordings of so many MB, as {name: contents}."""
        made = {}
        for i, size in enumerate(megabytes):
            name = f"audio_2701{day:02d}_{i:02d}0000_32bit_orig.wav"
            made[name] = os.urandom(size << 20)
            (path / name).write_bytes(made[name])
            os.utime(path / name, (1.8e9 + 1000 * i,) * 2)
        return made

    def on_nas(self):
        return {path.name: path.read_bytes() for path in self.nas.iterdir()}

    def halfway(self, name, action, *options):
        """Does something while this recording is on its way."""
        def wait():
            while not any(p.stat().st_size > 5 << 20 for p in self.nas.glob(f"{name}.*.partial")):
                time.sleep(0.02)
            action()
        m.RCLONE += ["--bwlimit", "20M", *options]
        threading.Thread(target=wait, daemon=True).start()
        m.main()
        m.RCLONE = list(OPTIONS)

    def test_moves_and_ejects(self):
        mic = self.plug_in()
        (mic / "System Volume Information").mkdir(exist_ok=True)
        (mic / "System Volume Information/IndexerVolumeGuid").write_text("x")
        made = self.record(mic, 1, 5, 0, 12)
        m.main()
        self.assertFalse(os.path.ismount(mic))
        self.assertEqual(self.on_nas(), made)
        times = [round(path.stat().st_mtime) for path in sorted(self.nas.iterdir())]
        self.assertEqual(times, [1.8e9, 1.8e9 + 1000, 1.8e9 + 2000])
        self.assertEqual(self.warnings, [])
        (subject, text), = self.mails
        self.assertRegex(subject, r"^✅ MIC PRO T: 3 opnames, 17,8 MB in 0:\d\d$")
        self.assertIn("audio_270101_020000_32bit_orig.wav  12,6 MB\n", text)
        self.assertNotIn("Nog op de mic", text)

    def test_nothing_on_it(self):
        mic = self.plug_in()
        m.main()
        self.assertFalse(os.path.ismount(mic))
        self.assertEqual([subject for subject, text in self.mails], ["✅ MIC PRO T: was al leeg"])

    def test_never_changes_what_is_there(self):
        mic = self.plug_in()
        same, other, half = made = self.record(mic, 1, 5, 5, 5)
        there = {same: made[same], other: os.urandom(5 << 20), half: made[half][:2 << 20]}
        for name, contents in there.items():
            (self.nas / name).write_bytes(contents)
        m.main()
        self.assertEqual(self.on_nas(), there)
        self.assertEqual(sorted(path.name for path in mic.glob("audio_*.wav")), [other, half])
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("Van 2 opnames staat al iets anders", self.warnings[0])
        (subject, text), = self.mails
        self.assertRegex(subject, "^⚠️ MIC PRO T: Van 2 opnames staat al iets anders")
        self.assertIn("Verplaatst: 1 opname, 5,2 MB\n", text)
        self.assertRegex(text, f"(?s)Nog op de mic: 2 opnames\n\n{other}.*{half}")
        m.warn = lambda name, text: False  # the window is still there
        m.main()
        self.assertEqual(len(self.mails), 1)

    def test_pulled_out_halfway(self):
        mic = self.plug_in()
        made = self.record(mic, 1, 5, 40, 5)
        first, second, third = made
        self.halfway(second, lambda: hdiutil("detach", "-force", mic))
        self.assertEqual(self.on_nas(), {first: made[first]})
        self.assertRegex(self.mails[0][0], "^⚠️ MIC PRO T: Losgehaald")
        self.assertIn("Nog op de mic: 2 opnames", self.mails[0][1])
        self.plug_in()
        m.main()
        self.assertRegex(self.mails[1][0], "^✅ MIC PRO T: 2 opnames, 47,2 MB in ")
        self.assertEqual(self.on_nas(), made)
        self.assertFalse(os.path.ismount(mic))
        self.assertEqual(self.warnings, [])

    def test_nas_drops_out_halfway(self):
        mic = self.plug_in()
        made = self.record(mic, 1, 5, 40, 5)
        first, second, third = made
        # by itself rclone keeps trying for minutes, which is fine for a NAS that restarts, but not for a test
        self.halfway(second, lambda: self.stop_nas(self.server), "--low-level-retries", "1")
        whole = {name: contents for name, contents in self.on_nas().items() if not name.endswith(".partial")}
        self.assertEqual(whole, {first: made[first]})
        self.assertEqual(sorted(path.name for path in mic.glob("audio_*.wav")), [second, third])
        self.assertEqual(len(self.warnings), 1)
        self.start_nas()
        m.main()
        self.assertEqual(self.on_nas(), made)  # the half file is gone too
        self.assertFalse(os.path.ismount(mic))

    def test_nas_that_answers_late(self):
        mic = self.plug_in()
        made = self.record(mic, 1, 5)
        self.stop_nas(self.server)
        m.PATIENCE = [1] * 9
        threading.Timer(12, self.start_nas).start()
        m.main()
        self.assertEqual(self.on_nas(), made)
        self.assertEqual((os.path.ismount(mic), self.warnings, len(self.mails)), (False, [], 1))

    def test_no_md5_on_the_nas(self):
        mic = self.plug_in()
        made = self.record(mic, 1, 5, 5)
        there = {list(made)[0]: os.urandom(5 << 20)}  # the same size, but something else
        (self.nas / list(made)[0]).write_bytes(there[list(made)[0]])
        self.set_target("no_such_command")
        m.main()
        self.assertEqual(self.on_nas(), there)
        self.assertEqual(sorted(path.name for path in mic.glob("audio_*.wav")), list(made))
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("Van 1 opname staat al iets anders", self.warnings[0])

    def test_more_microphones(self):
        blocked, second = self.plug_in("A"), self.plug_in("B", "MIC PRO 1")
        self.record(blocked, 1, 5)
        made = self.record(second, 2, 5, 40)
        (self.nas / "audio_270101_000000_32bit_orig.wav").write_bytes(b"something else")
        late = {}
        def plug_in_third():
            late.update(self.record(self.plug_in("C", "MIC PRO 2"), 3, 5))
        self.halfway(list(made)[1], plug_in_third)
        self.assertTrue(os.path.ismount(blocked))
        self.assertFalse(os.path.ismount(second))
        self.assertFalse(os.path.ismount(m.VOLUMES / "MIC PRO 2"))
        there = self.on_nas()
        self.assertEqual(there.pop("audio_270101_000000_32bit_orig.wav"), b"something else")
        self.assertEqual(there, {**made, **late})
        self.assertEqual([warning[:9] for warning in self.warnings], ["MIC PRO A"])
        subjects = [subject[:12] for subject, text in self.mails]
        self.assertEqual(subjects, ["⚠️ MIC PRO A", "✅ MIC PRO B:", "✅ MIC PRO C:"])

    def test_no_green_check_without_proof(self):
        """If rclone is content, but does not name every recording, then something is wrong."""
        mic = self.plug_in()
        self.record(mic, 1, 5, 5)
        m.move = lambda path: ({"audio_270101_000000_32bit_orig.wav"}, [])
        m.main()
        self.assertTrue(os.path.ismount(mic))
        self.assertEqual(self.mails[0][0][:14], "⚠️ MIC PRO T: ")
        self.assertIn("Nog op de mic: 1 opname\n", self.mails[0][1])

    def test_mail(self):
        """What goes to Gmail, and that no mail is no reason to stop."""
        item = 'keychain: "x"\nattributes:\n    "acct"<blob>="me@example.com"\n    "svce"<blob>="y"\n'
        def security(command, **options):
            return mock.Mock(stdout=(b"abcd efgh ijkl mnop\n" if command[-1] == "-w" else item.encode()))
        with mock.patch.object(m.smtplib, "SMTP_SSL") as gmail, mock.patch.object(m.subprocess, "run", security):
            MAIL("✅ MIC PRO T: klaar", "Één regel\n")
            server = gmail.return_value.__enter__.return_value
            server.login.assert_called_once_with("me@example.com", "abcdefghijklmnop")
            message, = server.send_message.call_args[0]
            self.assertEqual((message["To"], message["Subject"]), ("me@example.com", "✅ MIC PRO T: klaar"))
            self.assertEqual(message.get_content(), "Één regel\n")
            for error in m.smtplib.SMTPAuthenticationError(535, b"no"), OSError("offline"), TimeoutError("slow"):
                gmail.side_effect = error
                MAIL("x", "y")
        said = m.JOURNAL.read_text()
        self.assertEqual((said.count("gemaild"), said.count("geen mail: ")), (1, 3))

    def test_the_button_closes_the_window(self):
        click = """
            const click = type => app.postEventAtStart(
                $.NSEvent.mouseEventWithTypeLocationModifierFlagsTimestampWindowNumberContextEventNumberClickCountPressure(
                    type, $.NSMakePoint(width - 54, 29), 0, 0, panel.windowNumber, $(), 0, 1, 1), false);
            click(1); click(2);  // the left button goes down and up
        """
        script = m.red_window.POPUP.replace("$.NSBeep();", click)
        command = ["/usr/bin/osascript", "-l", "JavaScript", "-e", script, "Test", "Ik verdwijn vanzelf.", "test"]
        subprocess.run(command, check=True, timeout=10)  # it ends when the window closes

    def test_something_else_with_that_name(self):
        disk = self.plug_in()
        (disk / ".dev_info.json").unlink()
        made = self.record(disk, 1, 5)
        m.main()
        self.assertTrue(os.path.ismount(disk))
        self.assertEqual((self.on_nas(), self.warnings), ({}, []))
        self.assertEqual([path.name for path in disk.glob("audio_*.wav")], list(made))


if __name__ == "__main__":
    unittest.main(warnings="ignore")
