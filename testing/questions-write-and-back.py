#!/usr/bin/env python3
"""Every question my-uhs asks takes w (write a note) and Esc (back).

The real case: `my-uhs use GAME` at a terminal, its menu question. w was "unknown command: w"; it opens the
editor, the note is kept, and the question is asked again. Checked from a pipe, a key per line, and at a
pseudo-terminal, as it is typed: the menu, a chapter past 9, the hints, the end of the hints, `pull`'s pick
among several matches, Esc, Ctrl-C, Ctrl-D. Where there is no pseudo-terminal (a sandbox) the last line says
what was skipped. Reaches no network: the remote catalog is a file:// URL.

    python3 testing/questions-write-and-back.py [MY-UHS.PY]
"""
from __future__ import annotations

import fcntl
import importlib.machinery
import importlib.util
import json
import os
import pty
import re
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = Path(sys.argv[1]).absolute() if len(sys.argv) > 1 else HERE.parent / "my-uhs.py"
WAIT = 15.0                             # seconds a screen may take to show what is expected
CTRL_C, CTRL_D, CTRL_S, ESC = "\x03", "\x04", "\x13", "\x1b"
FAILS: list[str] = []


def check(ok: bool, what: str) -> None:
    print(("ok    " if ok else "FAIL  ") + what)
    if not ok:
        FAILS.append(what)


class Terminal:
    """my-uhs run with ARGS at a pseudo-terminal of its own."""

    def __init__(self, home: Path, *args: str) -> None:
        self.seen = ""
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            env = {**os.environ, "HOME": str(home), "TERM": "xterm-256color"}
            os.execve(sys.executable, [sys.executable, str(TOOL), "-c", str(home / "my-uhs.conf"), *args], env)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, 0, 0))

    def _more(self, wait: float) -> bool:
        """Read what it drew within WAIT seconds; False: nothing, or it ended."""
        if not select.select([self.fd], [], [], wait)[0]:
            return False
        try:
            data = os.read(self.fd, 65536)
        except OSError:                 # its end closed
            return False
        self.seen += data.decode("utf-8", "replace")
        return bool(data)

    def until(self, pattern: str) -> bool:
        """Whether PATTERN shows up; what was drawn up to its end is then behind."""
        end = time.monotonic() + WAIT
        while True:
            if found := re.search(pattern, self.seen, re.DOTALL):
                self.seen = self.seen[found.end():]
                return True
            if time.monotonic() > end or not self._more(end - time.monotonic()):
                return False

    def type(self, keys: str) -> None:
        os.write(self.fd, keys.encode())

    def end(self) -> int:
        """Its exit status, once it ended by itself; killed after WAIT: -9."""
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            self._more(0.05)
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                os.close(self.fd)
                return os.waitstatus_to_exitcode(status)
        os.kill(self.pid, 9)
        os.waitpid(self.pid, 0)
        os.close(self.fd)
        return -9


def make_home(tmp: Path) -> Path:
    """A home with a config, a game of 12 chapters, and a remote catalog of two games."""
    home = tmp / "home"
    venv = home / ".python.venv" / "my-uhs" / "bin"
    venv.mkdir(parents=True)
    (venv / "python3").symlink_to(sys.executable)       # the tool runs as it is, building no environment
    loader = importlib.machinery.SourceFileLoader("my_uhs", str(TOOL))      # deployed, it has no suffix
    spec = importlib.util.spec_from_loader("my_uhs", loader)
    assert spec is not None
    my_uhs = importlib.util.module_from_spec(spec)
    sys.modules["my_uhs"] = my_uhs
    loader.exec_module(my_uhs)
    text = "# Test Game\n" + "".join(
        f"\n## Chapter {n}\n\n### Question {n}?\n\n- first hint {n}\n- second hint {n}\n" for n in range(1, 13))
    title, root = my_uhs.parse_notes_markdown(text)
    (home / "game.uhs").write_bytes(my_uhs.encode_uhs(root, title))
    remote = ""
    for name in ("quest1", "quest2"):
        with zipfile.ZipFile(home / f"{name}.zip", "w") as z:
            z.write(home / "game.uhs", f"{name}.uhs")
        remote += (f"<FILE><FTITLE>Quest {name[-1]}</FTITLE><FNAME>{name}.uhs</FNAME>"
                   f"<FURL>file://{home}/{name}.zip</FURL><FDATE>1</FDATE><FSIZE>1</FSIZE>"
                   f"<FFULLSIZE>1</FFULLSIZE></FILE>\n")
    (home / "remote.xml").write_text(remote)
    (home / "my-uhs.conf").write_text(
        f"[my-uhs]\ncatalog_dir = {home}/catalog\ncatalog_url = file://{home}/remote.xml\n"
        f"logfile = {home}/my-uhs.log\ncolor = never\n")
    return home


def notes(home: Path) -> str:
    """All that was written with w."""
    return "".join(p.read_text() for p in sorted((home / "catalog" / "notes").glob(",*.md")))


def revealed(home: Path) -> object:
    """The number of hints `use` would show again when resumed."""
    state = home / "catalog" / "use-state.json"
    entries = list(json.loads(state.read_text()).values()) if state.is_file() else []
    return entries[0].get("revealed") if entries else None


MENU = r"12\. / Chapter 12.*\[q\]uit: "
HINTS = r"\[↩\] reveal hint {}/2.*\[q\]uit: "


def use_menu(home: Path) -> None:
    t = Terminal(home, "use", str(home / "game.uhs"))
    check(t.until(MENU), "use: the menu question is asked, with its keys")
    t.type("w")
    time.sleep(0.5)
    t.type("the lamp is missing" + CTRL_S)
    check(t.until(r"\[q\]uit: "), "use, the menu: w writes, then the question is asked again")
    check("the lamp is missing" in notes(home), "use, the menu: the note is kept")
    check("game.uhs" in notes(home) and "Test Game" in notes(home), "the note says where it was written")
    t.type(ESC)
    check(t.until("already at the top.*" + MENU), "use, the menu at the top: Esc says so and asks again")
    t.type("b")
    check(t.until(r"'b' is no key here.*\[q\]uit: "), "use, the menu: b is refused")
    t.type("12")
    check(t.until(r"Test Game › Chapter 12\b.*\[q\]uit: "), "two digits open chapter 12")
    t.type(ESC)
    check(t.until(MENU), "Esc goes back to the chapters")
    t.type("1")
    check(t.until(r"open 1\b.*: "), "a 1 that may become 10, 11 or 12 asks for the next digit")
    t.type(ESC)
    check(t.until(r"\[q\]uit: "), "Esc there takes the 1 back")
    t.type("1\r")
    check(t.until(r"Test Game › Chapter 1\r?\n.*\[q\]uit: "), "1 and Return open chapter 1")
    t.type(ESC)
    check(t.until(MENU), "Esc returns from chapter 1 to the chapters")
    t.type("q")
    check(t.until(r"bye\.") and t.end() == 0, "q quits, rc 0")


def use_hints(home: Path) -> None:
    t = Terminal(home, "use", str(home / "game.uhs"))
    t.until(MENU)
    t.type("2")
    t.until(r"\[q\]uit: ")
    t.type("1")
    check(t.until(HINTS.format(1)), "the hints question is asked")
    t.type("w")
    time.sleep(0.5)
    t.type("hint one is wrong" + CTRL_S)
    check(t.until(HINTS.format(1)) and "hint one is wrong" in notes(home), "the hints: w writes and asks again")
    t.type(ESC)
    check(t.until(r"Test Game › Chapter 2\r?\n.*\[q\]uit: "), "the hints: Esc goes back")
    t.type("1")
    t.until(HINTS.format(1))
    t.type("\r")
    check(t.until("first hint 2.*" + HINTS.format(2)), "Return reveals the first hint")
    t.type(CTRL_C)
    check(t.until("saved location") and t.end() == 130, "Ctrl-C stops with rc 130, saying the place is saved")
    check(revealed(home) == 1, f"Ctrl-C keeps the revealed hint [{revealed(home)}]")
    t = Terminal(home, "use", str(home / "game.uhs"))
    check(t.until(r"first hint 2 \(resumed\).*" + HINTS.format(2)), "the next run resumes there")
    t.type("\r")
    check(t.until(r"end of hints.*\[q\]uit: "), "the end of the hints asks")
    t.type("w")
    time.sleep(0.5)
    t.type("solved" + CTRL_S)
    check(t.until(r"\[q\]uit: ") and "solved" in notes(home), "the end of the hints: w writes and asks again")
    t.type(ESC)
    check(t.until(r"Test Game › Chapter 2\r?\n.*\[q\]uit: "), "the end of the hints: Esc goes back")
    t.type(CTRL_D)
    check(t.until(r"bye\.") and t.end() == 0, "Ctrl-D quits, rc 0")


def pull(home: Path) -> None:
    files = home / "catalog" / "files"
    t = Terminal(home, "pull", "quest")
    check(t.until(r"\[1 2\] pull.*\[⎋\] back: "), "pull: two matches are offered with [⎋] back")
    t.type("w")
    time.sleep(0.5)
    t.type("which quest" + CTRL_S)
    check(t.until(r"\[1 2\] pull.*: ") and "which quest" in notes(home), "pull: w writes and asks again")
    t.type(ESC)
    check(t.end() == 0 and not list(files.glob("*.uhs")), "pull: Esc pulls nothing, rc 0")
    t = Terminal(home, "pull", "quest")
    t.until(r"\[1 2\] pull.*: ")
    t.type("2")
    rc = t.end()
    got = sorted(p.name for p in files.glob("*.uhs"))
    check(rc == 0 and got == ["quest2.uhs"], f"pull: 2 pulls the second [rc {rc}, {got}]")


def run(tool: Path, home: Path, typed: str, *args: str) -> subprocess.CompletedProcess[str]:
    """TOOL run with TYPED coming from a pipe."""
    return subprocess.run([sys.executable, str(tool), "-c", str(home / "my-uhs.conf"), *args], input=typed,
                          capture_output=True, text=True, timeout=WAIT * 2, env={**os.environ, "HOME": str(home)})


def pipe(home: Path) -> None:
    """Every question of `use`, a key per line; needs no terminal."""
    game = str(home / "game.uhs")
    state = home / "catalog" / "use-state.json"

    def use(typed: str) -> tuple[int, str]:
        state.unlink(missing_ok=True)
        done = run(TOOL, home, typed, "use", game)
        return done.returncode, done.stdout

    rc, said = use(f"w lamp missing\n{ESC}\nq\n")
    check("[⎋] back" in said and "[b]ack" not in said,
          "pipe, the menu: navigation is drawn as [⎋] back")
    asked = len(re.findall(r"\[q\]uit: ", said))
    check(rc == 0 and asked == 3 and "lamp missing" in notes(home) and "already at the top" in said,
          f"pipe, the menu: w writes and asks again, Esc at the top says so [rc {rc}, asked {asked} times]")
    check("game.uhs: Test Game" in notes(home), "the note says where it was written")
    rc, said = use(f"1\n2\n1\nw hint wrong\n\n\nw solved\n{ESC}\n{ESC}\nq\n")
    check(rc == 0 and "hint wrong" in notes(home) and "solved" in notes(home),
          f"pipe, the hints and their end: w writes [rc {rc}]")
    check(said.count("reveal hint 1/2") == 2 and "second hint 12" in said, "pipe: 1 then 2 is chapter 12, its hints asked")
    check(re.search(r"end of hints.*Test Game › Chapter 12\n.*/ Chapter 1\n", said, re.DOTALL) is not None,
          "pipe, the end of the hints: Esc goes back, and back again")
    rc, said = use(f"1\n{ESC}\n2\n1\n{ESC}\n{ESC}\nq\n")
    check(rc == 0 and "Test Game › Chapter 1\n" not in said and said.count("/ Chapter 1\n") == 2,
          f"pipe: Esc cancels a first digit and leaves the hints and chapter [rc {rc}]")
    rc, said = use("3\n1\n\n")
    check(rc == 0 and "bye." in said and revealed(home) == 1,
          f"pipe: its end quits, the revealed hint kept [rc {rc}, {revealed(home)}]")


def alone(home: Path, tmp: Path) -> None:
    """The file copied without its part."""
    copy = tmp / "bin" / "my-uhs"
    copy.parent.mkdir()
    shutil.copy(TOOL, copy)
    done = run(copy, home, "q\n", "use", str(home / "game.uhs"))
    said = done.stderr.strip()
    check(done.returncode != 0 and "my_term.py" in said and "\n" not in said,
          f"without my_term.py: one line says so [rc {done.returncode}]")
    done = run(copy, home, "", "list")
    check(done.returncode == 0, f"without my_term.py: what asks nothing works [rc {done.returncode}]")


def main() -> int:
    source = TOOL.read_text()
    waits = [str(n) for n, text in enumerate(source.splitlines(), 1)
             if re.search(r"\binput\(|setcbreak|setraw|stdin\.read", text)]
    check(not waits, f"no line of my-uhs.py waits for the person itself [{' '.join(waits) or 'none'}]")
    with tempfile.TemporaryDirectory(prefix="my-uhs-questions.") as folder:
        tmp = Path(folder).resolve()
        home = make_home(tmp)
        pipe(home)
        alone(home, tmp)
        shutil.rmtree(home / "catalog")
        try:
            for fd in os.openpty():
                os.close(fd)
        except OSError as e:            # a sandbox may refuse one
            skipped = f"; SKIPPED, no pseudo-terminal here ({e}): use_menu, use_hints, pull"
        else:
            skipped = ""
            for part in (use_menu, use_hints, pull):
                part(home)
    print((f"{len(FAILS)} failed" if FAILS else "all passed") + skipped)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
