#!/usr/bin/env python3
"""
Vibe Tracker 설치: 필요한 패키지를 받고, 어디서나 vibetracker 로 켤 수 있게 zsh · bash 에 등록합니다.
실행 방법 (앱을 켤 파이썬으로):
  python install.py

여러 번 실행해도 됩니다. 폴더를 옮기거나 파이썬을 바꿨으면 다시 실행하세요.
등록을 지우려면 ~/.zshrc · ~/.bashrc 에서 아래 두 표시와 그 사이를 지웁니다.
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
    """등록할 설정 파일: 이미 있는 것 모두와, 없더라도 지금 쓰는 셸의 것."""
    zsh = Path(zdotdir or home) / ".zshrc"
    bash = home / (".bash_profile" if sys.platform == "darwin" else ".bashrc")   # macOS 의 터미널은 .bashrc 를 읽지 않습니다.
    used = {"zsh": zsh, "bash": bash}.get(Path(login_shell).name)
    return [rc for rc in (zsh, bash) if rc.is_file() or rc == used]


def make_block() -> str:
    command = f"VIBE_TRACKER_PYTHON={shlex.quote(sys.executable)} sh {shlex.quote(str(APP_DIR / 'vibetracker.sh'))}"
    return f"{BEGIN}\nalias vibetracker={shlex.quote(command)}\n{END}\n"


def register(rc: Path) -> bool:
    """설정 파일의 끝에 적습니다. 전에 적은 것이 있으면 그 자리만 바꾸고, 나머지 줄은 건드리지 않습니다. 바뀌었으면 True."""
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
        sys.exit("\n패키지를 설치하지 못했습니다. 위의 내용을 확인한 뒤 다시 실행해 주세요. vibetracker 는 아직 등록하지 않았습니다.")
    if os.name == "nt":
        print("\n설치했습니다. 켜기: python vibe_tracker_app.py")
        return
    files = find_rc_files(Path.home(), os.getenv("SHELL", ""), os.getenv("ZDOTDIR", ""))
    if not files:
        print("\n설치했습니다. zsh · bash 설정 파일이 없어 vibetracker 는 등록하지 않았습니다. 켜기: ./vibetracker.sh")
        return
    print()
    for rc in files:
        print(f"{rc}: {'vibetracker 를 등록했습니다' if register(rc) else '이미 등록되어 있습니다'}")
    print("\n새 터미널을 열고 vibetracker 를 입력하면 켜집니다. 다시 켜기: vibetracker restart   끄기: vibetracker stop")


if __name__ == "__main__":
    if sys.argv[1:]:      # 옵션은 없습니다. --help 를 붙였는데 설치해 버리지 않게
        sys.exit(__doc__.strip())
    main()
