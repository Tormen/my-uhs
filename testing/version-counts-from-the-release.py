#!/usr/bin/env python3
"""--version counts from the RELEASE COMMIT, never from the nearest tag.

The real case (sh/my-appleRAID on ada, 2026-12-09): after an untagged
`my-rollout release` (v8.3) and one commit, --version read
'v8.3+27 (v8.2-27-g6f0cfe9: 27 commit(s) past v8.2, unreleased ...)' --
the number from the release, the count from the last tag.  my-uhs counted
the same way ('v2.4+13 (v2.4-13-gcbb6db4: ...)').

Each check is built to catch the answer that looks right and is not:
  - at the untagged release itself: no '+N' counted from the older tag;
  - one commit past it: '+1', the release commit as its base, no v8.2;
  - a copy with no git: its stamp only, never a stale describe string;
  - a copy promoted into a foreign repo (tagged v9.9): its stamp only;
  - the tool inside a shared container, past a sibling's commit: its stamp
    only, never the sibling's commits counted as its own.

Run:  python3 testing/version-counts-from-the-release.py [<my-uhs.py>]
      (the argument points it at another copy, e.g. a neutered one)
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE.parent / "my-uhs.py"

# No git setting of the user's (hooks, signing, identity) reaches the test.
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")

FAILS: list[str] = []


def check(ok: bool, what: str) -> None:
    print(f"{'ok' if ok else 'FAIL'}  {what}")
    if not ok:
        FAILS.append(what)


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), "-c", "user.name=t",
                        "-c", "user.email=t@example.invalid", *args],
                       capture_output=True, text=True, env=ENV, check=True)
    return r.stdout.strip()


def commit_all(repo: Path, msg: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg)
    return git(repo, "rev-parse", "--short", "HEAD")


def set_version(path: Path, version: str, commit: str) -> None:
    src = path.read_text()
    src = re.sub(r'^SCRIPT_VERSION\s*=\s*"[^"]*"', f'SCRIPT_VERSION = "{version}"',
                 src, count=1, flags=re.MULTILINE)
    src = re.sub(r'^SCRIPT_COMMIT\s*=\s*"[^"]*"', f'SCRIPT_COMMIT  = "{commit}"',
                 src, count=1, flags=re.MULTILINE)
    path.write_text(src)


def version_line(path: Path) -> str:
    r = subprocess.run([sys.executable, str(path), "--version"],
                       capture_output=True, text=True, env=ENV, timeout=60)
    return (r.stdout + r.stderr).splitlines()[0] if (r.stdout + r.stderr) else ""


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        vr = t / "vr"
        vr.mkdir()
        git(vr, "init", "-q")
        tool = vr / "my-uhs.py"
        tool.write_text(TOOL.read_text())
        set_version(tool, "v8.2", "")
        commit_all(vr, "release v8.2")
        git(vr, "tag", "v8.2")
        (vr / "README").write_text("work\n")
        base = commit_all(vr, "work past v8.2")
        set_version(tool, "v8.3", base)          # as `my-rollout release` does: no tag
        rel = commit_all(vr, "my-uhs: release v8.3")

        line = version_line(tool)
        check(line.startswith(f"my-uhs v8.3 ({rel}: the v8.3 release commit, build "),
              f"at the untagged release: '{line}'")

        (vr / "README").write_text("work\ntest\n")
        head = commit_all(vr, "one test commit")
        line = version_line(tool)
        check(line.startswith(f"my-uhs v8.3+1 ({rel}..{head}: 1 commit(s) past the "
                              "v8.3 release, unreleased, build "),
              f"one commit past it: '{line}'")
        check("v8.2" not in line, "...and the older tag v8.2 is no base")

        nogit = t / "nogit"
        nogit.mkdir()
        (nogit / "my-uhs.py").write_text(tool.read_text())
        line = version_line(nogit / "my-uhs.py")
        check(line.startswith(f"my-uhs v8.3 (commit {base}, build "),
              f"a copy with no git shows its stamp: '{line}'")

        fr = t / "fr"
        fr.mkdir()
        git(fr, "init", "-q")
        (fr / "my-uhs.py").write_text(tool.read_text())
        commit_all(fr, "promote")
        git(fr, "tag", "v9.9")
        line = version_line(fr / "my-uhs.py")
        check(line.startswith(f"my-uhs v8.3 (commit {base}, build "),
              f"a copy in a foreign repo shows its stamp: '{line}'")

        ct = t / "ct"
        (ct / "py" / "my-uhs").mkdir(parents=True)
        git(ct, "init", "-q")
        shared = ct / "py" / "my-uhs" / "my-uhs.py"
        shared.write_text(TOOL.read_text())
        set_version(shared, "v8.2", "")
        cbase = commit_all(ct, "release v8.2")
        set_version(shared, "v8.3", cbase)
        commit_all(ct, "my-uhs: release v8.3")
        (ct / "sibling").write_text("another project's work\n")
        commit_all(ct, "a sibling's commit")
        line = version_line(shared)
        check(line.startswith(f"my-uhs v8.3 (commit {cbase}, build "),
              f"inside a shared container: its stamp, no sibling counted: '{line}'")

    print(f"\n{'FAILED: ' + str(len(FAILS)) if FAILS else 'all passed'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
