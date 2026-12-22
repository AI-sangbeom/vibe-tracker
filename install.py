#!/usr/bin/env python3
"""
Install Vibe Tracker: get the packages it needs and add the vibetracker command to zsh and bash.
Usage (with the Python that will run the app):
  python install.py

It is safe to run again. Do so after moving the folder or changing the Python you use.
To remove the command, delete the two "vibe-tracker" marks and the lines between them in ~/.zshrc and ~/.bashrc.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import List

APP_DIR = Path(__file__).resolve().parent
BEGIN, END = "# >>> vibe-tracker >>>", "# <<< vibe-tracker <<<"


def find_rc_files(home: Path, login_shell: str, zdotdir: str = "") -> List[Path]:
    """The settings files to change: every one that exists, and the one of the current shell even if it does not."""
    zsh = Path(zdotdir or home) / ".zshrc"
    bash = home / (".bash_profile" if sys.platform == "darwin" else ".bashrc")   # The macOS terminal does not read .bashrc.
    used = {"zsh": zsh, "bash": bash}.get(Path(login_shell).name)
    return [rc for rc in (zsh, bash) if rc.is_file() or rc == used]


def make_block() -> str:
    command = f"VIBE_TRACKER_PYTHON={shlex.quote(sys.executable)} sh {shlex.quote(str(APP_DIR / 'vibetracker.sh'))}"
    return f"{BEGIN}\nalias vibetracker={shlex.quote(command)}\n{END}\n"


def register(rc: Path) -> bool:
    """Write the command at the end of the file, or replace it where it was written before. Other lines stay as they are. True if the file changed."""
    old = rc.read_bytes() if rc.is_file() else b""
    block = make_block().encode()
    pattern = re.compile(re.escape(BEGIN.encode()) + rb"\n.*?" + re.escape(END.encode()) + rb"\n?", re.S)
    if pattern.search(old):
        new = pattern.sub(lambda _: block, old, count=1)
    else:
        new = old + (b"" if not old or old.endswith(b"\n") else b"\n") + (b"\n" if old else b"") + block
    if new == old:
        return False
    rc.write_bytes(new)
    return True


def main() -> None:
    if subprocess.call([sys.executable, "-m", "pip", "install", "-r", str(APP_DIR / "requirements.txt")]) != 0:
        sys.exit("\nCould not install the packages. Check the messages above, then run this again. The vibetracker command has not been added yet.")
    if os.name == "nt":
        print("\nInstalled. Start: python vibe_tracker_app.py")
        return
    files = find_rc_files(Path.home(), os.getenv("SHELL", ""), os.getenv("ZDOTDIR", ""))
    if not files:
        print("\nInstalled. The vibetracker command was not added, because there is no zsh or bash settings file. Start: ./vibetracker.sh")
        return
    print()
    for rc in files:
        print(f"{rc}: {'added the vibetracker command' if register(rc) else 'already up to date'}")
    print("\nOpen a new terminal and type vibetracker to start. Restart: vibetracker restart   Stop: vibetracker stop")


if __name__ == "__main__":
    if sys.argv[1:]:      # There are no options. Without this, --help would install.
        sys.exit(__doc__.strip())
    main()
