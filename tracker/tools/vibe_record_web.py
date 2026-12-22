#!/usr/bin/env python3
"""브라우저 화면을 쓰는 동안 자바스크립트 · 타입스크립트의 어느 함수가 실행됐는지 기록합니다 — Vibe Tracker 의 워크플로 맵용.

    python vibe_record_web.py http://localhost:5173       그 주소를 연 크롬 창이 새로 뜹니다. 화면을 쓴 뒤 창을 닫으세요
    python vibe_record_web.py -o 기록.json http://localhost:5173
    python vibe_record_web.py --profile 폴더 http://...    로그인 등을 그 폴더에 남겨 다음에 다시 씁니다

끝나면(Ctrl+C 로 멈춰도) 지금 폴더에 vibe_run_*.json 이 생깁니다. 그 파일을 워크플로 맵의 '디버깅'에 올리세요.
10초마다 중간 저장하므로 갑자기 꺼져도 그때까지의 기록이 남습니다.

남기는 것: 함수별 실행 횟수, 실행되지 않은 줄, 처리되지 않은 오류의 스택.
남기지 않는 것: 변수의 값, 입력한 글, 쿠키, 주소의 ? 뒤. 오류 메시지는 남으므로 거기 든 값은 들어갈 수 있습니다.
평소 쓰는 크롬과 따로 뜨는 빈 프로필이라 로그인은 새로 해야 하고, 끝나면 그 프로필은 지웁니다 (--profile 을 준 폴더는 남깁니다).
개발 서버가 바꿔서 보낸 코드(TS · JSX 등)는 소스맵으로 원본의 줄을 찾습니다.

이 파일 하나만 있으면 되고 다른 패키지는 필요 없습니다. 파이썬 3.8 이상, 크롬 · 엣지 · 크로미엄 · 브레이브 중 하나.
"""

import argparse
import base64
import bisect
import json
import os
import queue
import re
import shutil
import signal
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import unquote_to_bytes, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

SAVE_EVERY = 10.0
TAKE_EVERY = 1.0        # 기록을 브라우저에서 꺼내 오는 간격. 화면을 떠나거나 닫을 때는 그 순간에도 꺼냅니다.
ANSWER_WAIT = 5.0
MAX_MAP_BYTES = 200 * 1024 * 1024
# 화면을 만든 사람의 코드가 아닌 것: 외부 패키지, 개발 서버가 끼워 넣은 것, 확장 프로그램
OUTSIDE = re.compile(r"/node_modules/|/\.vite/|/@vite/|/@react-refresh|/@id/|^(?:chrome|chrome-extension|chrome-error|extensions|devtools|node|vibe-record):|webpack/(?:runtime|bootstrap)|\(webpack\)|^webpack:.*/external ")
BROWSERS = ("google-chrome", "google-chrome-stable", "chrome", "chromium", "chromium-browser", "microsoft-edge", "microsoft-edge-stable", "msedge", "brave-browser", "brave")
MAC_BROWSERS = ("Google Chrome", "Microsoft Edge", "Chromium", "Brave Browser")
WINDOWS_BROWSERS = (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe", r"Chromium\Application\chrome.exe",
                    r"BraveSoftware\Brave-Browser\Application\brave.exe")
clock = time.monotonic
# 새로고침하거나 다른 화면으로 가면 기록이 사라집니다. 떠나기 직전에 잠깐 멈추고, 그때 꺼냅니다. 화면의 코드와 섞이지 않는 자리에서 돕니다.
ON_LEAVE = "addEventListener('beforeunload', () => { debugger; });\n//# sourceURL=vibe-record:leave"


def say(text):
    print("[vibe-record] %s" % text, file=sys.stderr, flush=True)


# ── 브라우저와 이야기하기 ────────────────────────────────────────────────────

class Closed(Exception):
    """브라우저가 닫혔습니다."""


class WebSocket:
    """브라우저의 개발자 도구에 붙는 데 필요한 만큼만 만든 웹소켓."""

    def __init__(self, url):
        parts = urlsplit(url)
        self.sock = socket.create_connection((parts.hostname, parts.port), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                           "Sec-WebSocket-Version: 13\r\n\r\n" % (parts.path, parts.hostname, parts.port, key)).encode())
        self.data = bytearray()
        while b"\r\n\r\n" not in self.data:
            self._read()
        head, _, rest = bytes(self.data).partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise Closed()
        self.data = bytearray(rest)
        self.parts = []

    def _read(self):
        try:
            more = self.sock.recv(1 << 20)
        except socket.timeout:
            raise
        except OSError:
            raise Closed() from None
        if not more:
            raise Closed()
        self.data += more

    def send(self, text, kind=1):
        body = text if isinstance(text, bytes) else text.encode("utf-8", "surrogatepass")
        size = len(body)
        head = struct.pack("!BB", 0x80 | kind, 0x80 | size) if size < 126 else struct.pack("!BBH", 0x80 | kind, 0xFE, size) if size < 65536 \
            else struct.pack("!BBQ", 0x80 | kind, 0xFF, size)
        # 보내는 쪽은 가림값(mask)을 붙여야 합니다. 0 으로 가리면 내용은 그대로입니다.
        self.sock.settimeout(10)
        try:
            self.sock.sendall(head + b"\0\0\0\0" + body)
        except OSError:
            raise Closed() from None

    def _frame(self):
        """받아 둔 것에서 조각 하나를 꺼냅니다. 아직 덜 왔으면 None."""
        data = self.data
        if len(data) < 2:
            return None
        size, at = data[1] & 0x7F, 2
        if size >= 126:
            at = 4 if size == 126 else 10
            if len(data) < at:
                return None
            size = int.from_bytes(data[2:at], "big")
        if len(data) < at + size:
            return None
        first, body = data[0], bytes(data[at:at + size])
        del data[:at + size]
        return first, body

    def receive(self, wait):
        """글 하나. wait 초 안에 오지 않으면 None."""
        until = clock() + wait
        while True:
            frame = self._frame()
            if frame is None:
                left = until - clock()
                if left <= 0:
                    return None
                self.sock.settimeout(left)
                try:
                    self._read()
                except socket.timeout:
                    return None
                continue
            first, body = frame
            kind = first & 0x0F
            if kind == 8:
                raise Closed()
            if kind == 9:
                self.send(body, 10)
            elif kind in (0, 1, 2):
                self.parts.append(body)
                if first & 0x80:
                    text, self.parts = b"".join(self.parts), []
                    return text.decode("utf-8", "replace")


def find_browser():
    if sys.platform == "darwin":
        for folder in ("/Applications", os.path.expanduser("~/Applications")):
            for name in MAC_BROWSERS:
                path = "%s/%s.app/Contents/MacOS/%s" % (folder, name, name)
                if os.path.isfile(path):
                    return path
    if os.name == "nt":
        for tail in WINDOWS_BROWSERS:
            for folder in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
                path = os.path.join(os.environ.get(folder, ""), tail)
                if os.path.isfile(path):
                    return path
    return next((found for found in map(shutil.which, BROWSERS) if found), "")


def start_browser(path, profile, extra):
    """(프로세스, 개발자 도구 주소). 이 PC 안에서만, 쓰지 않는 포트로 엽니다."""
    # Ctrl+C 가 브라우저까지 바로 끄면 마지막 기록을 꺼낼 수 없어, 따로 떼어 띄웁니다.
    apart = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    process = subprocess.Popen([path, "--remote-debugging-port=0", "--user-data-dir=%s" % profile, "--no-first-run", "--no-default-browser-check",
                                *extra, "about:blank"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **apart)
    lines = queue.Queue()

    def drain():        # 계속 읽어 주지 않으면 브라우저가 멈출 수 있습니다.
        for line in process.stderr:
            lines.put(line.decode("utf-8", "replace"))
        lines.put(None)
    threading.Thread(target=drain, daemon=True).start()
    seen, until, address = [], clock() + 30, ""
    try:
        while clock() < until and not address:
            try:
                line = lines.get(timeout=0.5)
            except queue.Empty:
                continue
            if line is None:
                break
            found = re.search(r"DevTools listening on (ws://\S+)", line)
            address = found.group(1) if found else ""
            seen.append(line)
    finally:
        if not address:      # 켜지는 중에 Ctrl+C 를 눌러도 브라우저가 남지 않게
            process.kill()
            process.wait()
    if address:
        return process, address
    raise RuntimeError("브라우저를 띄우지 못했습니다: %s\n%s" % (path, "".join(seen[-5:])))


# ── 코드의 자리 ──────────────────────────────────────────────────────────────

def wide(text):
    """브라우저는 이모지 같은 글자를 두 칸으로 셉니다. 자리를 맞추려고 두 글자로 바꿉니다."""
    return re.sub("[\U00010000-\U0010ffff]", "??", text) if text and max(text) > "\uffff" else text


def merge(old, new):
    """겹치는 구간을 합칩니다."""
    out = []
    for start, end in sorted(old + new):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(end, out[-1][1]))
        else:
            out.append((start, end))
    return out


def rest(parts, size):
    """구간들을 뺀 나머지."""
    out, at = [], 0
    for start, end in parts + [(size, size)]:
        if start > at:
            out.append((at, start))
        at = max(at, end)
    return out


def ran_parts(functions):
    """브라우저가 준 구간들 → 실제로 실행된 구간. 구간 안에 다른 구간이 있으면 안쪽의 횟수가 맞는 것입니다."""
    ranges = sorted(((r["startOffset"], r["endOffset"], r["count"]) for f in functions for r in f["ranges"]), key=lambda r: (r[0], -r[1]))
    out, stack, at = [], [], 0

    def move(to):
        nonlocal at
        if stack and stack[-1][1] and to > at:
            out.append((at, to))
        at = max(at, to)
    for start, end, count in ranges:
        while stack and stack[-1][0] <= start:
            move(stack[-1][0])
            stack.pop()
        move(start)
        stack.append((end, count))
    while stack:
        move(stack[-1][0])
        stack.pop()
    return merge([], out)


DIGITS = {c: i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")}


def read_mappings(text):
    """소스맵의 mappings → 줄마다 [(칸, 원본 번호, 원본 줄, 원본 칸)]. 줄과 칸은 0부터"""
    rows, source, line, column = [], 0, 0, 0
    for row in text.split(";"):
        out, at = [], 0
        for piece in row.split(","):
            values, value, shift = [], 0, 0
            for char in piece:
                digit = DIGITS[char]
                value |= (digit & 31) << shift
                if digit & 32:
                    shift += 5
                else:
                    values.append(-(value >> 1) if value & 1 else value >> 1)
                    value = shift = 0
            if not values:
                continue
            at += values[0]
            if len(values) >= 4:
                source, line, column = source + values[1], line + values[2], column + values[3]
                out.append((at, source, line, column))
        out.sort()
        rows.append(out)
    return rows


class Script:
    """브라우저가 읽은 스크립트 하나. 새로고침해도 내용이 같으면 하나로 봅니다."""

    def __init__(self, event):
        self.url = event["url"]
        self.map_url = event.get("sourceMapURL") or ""
        self.first_line, self.first_column = event.get("startLine", 0), event.get("startColumn", 0)     # HTML 안의 <script> 가 시작하는 자리
        self.source = None
        self.calls = {}        # (이름, 시작, 끝) → 횟수
        self.ran = []          # 실행된 구간
        self.inner = []        # 함수들의 구간. 나머지는 파일 맨 위의 코드입니다.
        self.top_known = False
        self.starts = None
        self.points = None     # 소스맵의 자리들 [(받은 코드의 자리, 원본 번호, 원본 줄, 원본 칸)]. 소스맵이 없으면 None
        self.names, self.texts = [], []       # 원본들의 주소와 글

    def add(self, functions):
        self.ran = merge(self.ran, ran_parts(functions))
        self.inner = merge(self.inner, [(f["ranges"][0]["startOffset"], f["ranges"][0]["endOffset"]) for f in functions if not self.is_top(f["functionName"], f["ranges"][0]["startOffset"])])
        for f in functions:
            whole = f["ranges"][0]
            if whole["count"]:
                self.top_known = self.top_known or self.is_top(f["functionName"], whole["startOffset"])
                key = (f["functionName"], whole["startOffset"], whole["endOffset"])
                self.calls[key] = self.calls.get(key, 0) + whole["count"]

    def is_top(self, name, start):
        """파일 맨 위의 코드인지. 이름이 없고 첫 글자부터 시작하는 것 중 가장 긴 것이지만, 파일이 함수로 시작하는 일은 드물어 자리만 봅니다."""
        return not name and start == 0

    def prepare(self):
        if self.starts is None:
            self.source = wide(self.source or "")
            self.starts = [0] + [m.end() for m in re.finditer(r"\r\n|[\n\r\u2028\u2029]", self.source)]
            if self.map_url:
                self._load_map()

    def _load_map(self):
        try:
            if self.map_url.startswith("data:"):
                head, _, body = self.map_url.partition(",")
                raw, base = base64.b64decode(unquote_to_bytes(body)) if head.endswith(";base64") else unquote_to_bytes(body), self.url
            else:
                base = urljoin(self.url, self.map_url)
                raw = fetch(base, self.url)
            data = json.loads(re.sub(r"^\)\]\}'[^\n]*\n", "", raw.decode("utf-8", "replace")))
            root = data.get("sourceRoot") or ""
            names = [place_of(urljoin(base, (root.rstrip("/") + "/" if root else "") + (s or ""))) for s in data["sources"]]
            rows = read_mappings(data["mappings"])[:len(self.starts)]
            self.points = [(self.starts[n] + at, source, line, column) for n, row in enumerate(rows) for at, source, line, column in row if source < len(names)]
            self.names, self.texts = names, [t or "" for t in data.get("sourcesContent") or []]
        except Exception as exc:       # 소스맵이 없거나 깨졌으면 받은 코드의 줄로 적습니다.
            say("소스맵을 읽지 못했습니다: %s (%s)" % (place_of(self.url), exc))

    def plain(self, offset):
        """소스맵이 없을 때의 (파일 주소, 줄, 칸). 줄은 1부터"""
        line = bisect.bisect_right(self.starts, offset) - 1
        return place_of(self.url), line + self.first_line + 1, offset - self.starts[line] + (self.first_column if not line else 0)

    def place(self, offset):
        """받은 코드의 자리 → 원본의 (파일 주소, 줄, 칸). 원본에 없는 자리(도구가 끼워 넣은 코드)면 None."""
        if self.points is None:
            return self.plain(offset)
        at = bisect.bisect_right(self.points, (offset, float("inf"))) - 1
        if at < 0 or self.points[at][0] < self.starts[bisect.bisect_right(self.starts, offset) - 1]:       # 앞 줄의 것
            return None
        _, source, line, column = self.points[at]
        return self.names[source], line + 1, column

    def span(self, start, end):
        """함수의 원본 자리 (파일, 줄, 칸, 끝 줄, 정확한지). 줄이는 도구는 함수가 시작하고 끝나는 자리를 소스맵에 남기지 않기도 해서,
        그럴 때는 함수 안쪽의 줄들로 적습니다."""
        if self.points is None:
            path, line, column = self.plain(start)
            return path, line, column, self.plain(max(start, end - 1))[1], True
        inside = self.points[bisect.bisect_left(self.points, (start,)):bisect.bisect_left(self.points, (end,))]
        if not inside:       # 클래스의 메서드를 빼놓는 도구도 있습니다. 바로 앞의 자리(클래스가 시작하는 줄 등)로 적습니다.
            found = self.place(start)
            return found and (*found, found[1], False)
        source = inside[0][1]
        lines = [p[2] for p in inside if p[1] == source]
        first, last = inside[0], inside[-1]
        exact_start, exact_end = first[0] == start, last[0] == end - 1 and last[1] == source
        return (self.names[source], (first[2] if exact_start else min(lines)) + 1, first[3], (last[2] if exact_end else max(lines)) + 1, exact_start and exact_end)

    def original_name(self, name, path, line):
        """줄이면서 바뀐 이름(a · b1)이면 빈 글. 짧은 이름은 원본의 그 줄 근처에, 긴 이름은 원본 어디에든 있으면 바뀌지 않은 것으로 봅니다."""
        source = self.names.index(path) if self.points is not None and name else len(self.texts)
        if source >= len(self.texts) or not self.texts[source]:
            return name
        text, own = self.texts[source], name.rsplit(".", 1)[-1]
        near = text if len(own) > 2 else "\n".join(text.split("\n")[max(0, line - 4):line + 1])
        return name if re.search(r"(?<![\w$])%s(?![\w$])" % re.escape(own), near) else ""

    def functions(self):
        """[(파일, 이름, 줄, 칸, 끝 줄, 정확한지, 횟수)]"""
        self.prepare()
        for (name, start, end), count in sorted(self.calls.items(), key=lambda item: (item[0][1], -item[0][2])):
            if name.startswith("<") or self.is_top(name, start):      # 파일 맨 위의 코드는 lines 에서 압니다.
                continue
            found = self.span(start, end)
            if found and not OUTSIDE.search(found[0]):
                path, line, column, last, exact = found
                if not exact and self.source.startswith("constructor(", start):       # 브라우저는 클래스의 이름으로 적는데, 압축하면 그 이름이 바뀝니다.
                    name = "constructor"
                yield path, self.original_name(name, path, line), line, column, last, exact, count

    def lines(self):
        """{파일: {줄: 실행됐는지}}. 한 줄에 여러 자리가 있으면 하나라도 실행됐을 때 참입니다."""
        self.prepare()
        # 한 번 돌고 끝난 맨 위의 코드는 브라우저가 기록을 먼저 버리기도 합니다. 안의 함수가 있으니 돈 것은 확실합니다.
        ran = self.ran if self.top_known else merge(self.ran, rest(self.inner, len(self.source)))
        begins = [start for start, _ in ran]
        found = {}

        def touched(start, end):
            at = bisect.bisect_right(begins, start) - 1
            return at >= 0 and ran[at][1] > start or at + 1 < len(ran) and ran[at + 1][0] < end
        if self.points is not None:
            for at, source, line, _ in self.points:
                if not OUTSIDE.search(self.names[source]):
                    to = found.setdefault(self.names[source], {})
                    to[line + 1] = to.get(line + 1, False) or touched(at, at + 1)
            return found
        to = found[place_of(self.url)] = {}
        for n, begin in enumerate(self.starts):
            text = self.source[begin:self.starts[n + 1] if n + 1 < len(self.starts) else len(self.source)]
            if text.strip():
                to[n + self.first_line + 1] = touched(begin + len(text) - len(text.lstrip()), begin + len(text.rstrip()))
        return found


def place_of(url):
    """주소에서 비밀번호와 ? · # 뒤를 뗍니다. 토큰이 들어 있을 수 있습니다."""
    if not re.match(r"(?:https?|file):", url):
        return re.split(r"[?#]", url)[0]
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))


def fetch(url, script_url):
    """소스맵 파일. 스크립트와 같은 서버(또는 같은 PC 의 파일)에서만 받습니다."""
    here, there = urlsplit(url), urlsplit(script_url)
    if (here.scheme, here.netloc) != (there.scheme, there.netloc) or here.scheme not in ("http", "https", "file"):
        raise ValueError("다른 서버의 소스맵")
    context = None
    if here.scheme == "https" and here.hostname in ("localhost", "127.0.0.1", "::1"):       # 개발용 인증서
        context = ssl._create_unverified_context()
    with urlopen(Request(url, headers={"User-Agent": "vibe-record"}), timeout=10, **({"context": context} if context else {})) as answer:
        return answer.read(MAX_MAP_BYTES)


# ── 기록 ─────────────────────────────────────────────────────────────────────

class Recorder:
    def __init__(self, socket_, url, out):
        self.socket = socket_
        self.url = url
        self.out = os.path.abspath(out)
        self.commit = git_head()
        self.browser = ""
        self.started_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.started = clock()
        self.number = 0
        self.waiting = {}        # 보낸 번호 → 답이 오면 할 일
        self.pages = {}          # 붙어 있는 탭 · 창틀 · 워커: 세션 → 종류
        self.opened = False
        self.taking = set()      # 기록을 꺼내는 중인 세션
        self.pause = TAKE_EVERY
        self.scripts = {}        # 내용이 같은 스크립트를 하나로: (주소, 해시, 자리) → Script
        self.by_id = {}          # (세션, 브라우저가 붙인 번호) → Script
        self.shared = {}         # (주소, 브라우저가 붙인 번호) → Script. 같은 사이트의 탭들은 한 탭에서 꺼낼 때 다른 탭의 것도 함께 나옵니다.
        self.leaving = set()     # 떠나기 직전에 멈추려고 넣은 스크립트(ON_LEAVE): (세션, 번호)
        self.held = []           # 다른 탭의 기록을 꺼낸 뒤에 시작할 탭: [(늦어도 이때, 할 일)]
        self.uncaught = []
        self.stop = False

    # 주고받기

    def send(self, method, params=None, session="", then=None):
        self.number += 1
        if then:
            self.waiting[self.number] = then
        self.socket.send(json.dumps({"id": self.number, "method": method, "params": params or {}, **({"sessionId": session} if session else {})}))

    def pump(self, wait):
        """온 것을 하나 처리합니다."""
        late = [begin for until, begin in self.held if clock() >= until]
        for begin in late:
            begin()
        text = self.socket.receive(wait)
        if text is None:
            return False
        message = json.loads(text)
        if "id" in message:
            then = self.waiting.pop(message["id"], None)
            if then:
                then(message.get("result"))
        else:
            handle = getattr(self, "on_" + message["method"].replace(".", "_"), None)
            if handle:
                handle(message.get("params") or {}, message.get("sessionId") or "")
        return True

    def pump_until(self, done, wait):
        until = clock() + wait
        while not done() and clock() < until:
            self.pump(min(0.2, max(0.01, until - clock())))
        return done()

    # 탭이 열리고 닫힐 때

    # 새 탭 · 창틀 · 워커도 첫 줄부터 기록하게 잠깐 세워 둡니다. 확장 프로그램 등에는 붙지 않습니다.
    KINDS = ("page", "iframe", "worker", "shared_worker")
    WATCH = {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True, "filter": [{"type": kind} for kind in KINDS]}

    def start(self):
        self.send("Browser.getVersion", then=lambda r: setattr(self, "browser", (r or {}).get("product", "")))
        self.send("Target.setAutoAttach", self.WATCH)
        if not self.pump_until(lambda: "page" in self.pages.values(), 15):
            raise RuntimeError("브라우저의 탭에 연결하지 못했습니다.")
        session = next(s for s, kind in self.pages.items() if kind == "page")
        ready = []
        self.send("Runtime.evaluate", {"expression": "1"}, session, ready.append)        # 앞서 보낸 준비가 모두 끝났다는 뜻
        self.pump_until(lambda: ready, 15)
        self.send("Page.navigate", {"url": self.url}, session, self.on_opened)

    def on_opened(self, result):
        self.opened = True
        if (result or {}).get("errorText"):
            say("주소를 열지 못했습니다: %s (%s). 서버가 켜져 있는지 확인하세요. 켠 뒤 그 창에서 새로고침해도 됩니다." % (place_of(self.url), result["errorText"]))

    def on_Target_attachedToTarget(self, event, _):
        session, kind = event["sessionId"], event["targetInfo"]["type"]
        others = [s for s, k in self.pages.items() if k == "page"] if kind == "page" else []
        self.pages[session] = kind
        if not others:
            return self.begin(session, kind)
        # 기록을 켜면 같은 사이트의 다른 탭이 모아 둔 기록이 지워지므로, 먼저 꺼냅니다.
        left = set(others)

        def begin():
            self.held.remove(item)
            self.begin(session, kind)
        item = (clock() + 1.0, begin)
        self.held.append(item)

        def on_kept(result, other):
            self.keep(result, other)
            left.discard(other)
            if not left and item in self.held:
                begin()
        for other in others:
            self.send("Profiler.takePreciseCoverage", session=other, then=lambda result, s=other: on_kept(result, s))

    def begin(self, session, kind):
        self.send("Target.setAutoAttach", self.WATCH, session)
        self.send("Runtime.enable", session=session)
        self.send("Debugger.enable", session=session)
        self.send("Profiler.enable", session=session)
        self.send("Profiler.startPreciseCoverage", {"callCount": True, "detailed": True}, session)
        if kind in ("page", "iframe"):
            self.send("Page.enable", session=session)
            self.send("Page.addScriptToEvaluateOnNewDocument", {"source": ON_LEAVE, "worldName": "vibe-record"}, session)
        self.send("Runtime.runIfWaitingForDebugger", session=session)

    def on_Target_detachedFromTarget(self, event, _):
        self.pages.pop(event["sessionId"], None)
        self.taking.discard(event["sessionId"])

    def finished(self):
        return self.stop or self.opened and "page" not in self.pages.values()

    # 기록 꺼내기

    def on_Debugger_scriptParsed(self, event, session):
        url = event["url"]
        if url.startswith("vibe-record:"):
            self.leaving.add((session, event["scriptId"]))
        if not url or OUTSIDE.search(url) or event.get("scriptLanguage") == "WebAssembly":
            self.by_id.pop((session, event["scriptId"]), None)
            return
        key = (url, event.get("hash"), event.get("startLine"), event.get("startColumn"))
        script = self.scripts.get(key)
        if script is None:
            script = self.scripts[key] = Script(event)
        self.by_id[session, event["scriptId"]] = self.shared[url, event["scriptId"]] = script
        if script.source is None:
            def keep(result):
                if script.source is None and result:
                    script.source = result.get("scriptSource")
            self.send("Debugger.getScriptSource", {"scriptId": event["scriptId"]}, session, keep)

    def take(self):
        for session in list(self.pages):
            if session not in self.taking:       # 화면이 바빠 앞의 답이 아직이면 기다립니다.
                self.taking.add(session)
                self.send("Profiler.takePreciseCoverage", session=session, then=lambda result, s=session, at=clock(): self.on_taken(result, s, at))

    def on_Debugger_paused(self, event, session):
        """화면을 떠나기 직전(ON_LEAVE)이거나, 화면의 코드에 debugger; 가 있는 것입니다. 바로 이어서 돌게 합니다."""
        if any((session, f["location"]["scriptId"]) in self.leaving for f in event.get("callFrames", ())[:1]):
            self.send("Profiler.takePreciseCoverage", session=session, then=lambda result: self.keep(result, session))
        self.send("Debugger.resume", session=session)

    def on_taken(self, result, session, asked):
        self.taking.discard(session)
        self.keep(result, session)
        self.pause = min(5.0, max(TAKE_EVERY, 5 * (clock() - asked)))       # 큰 화면에서 꺼내느라 느려지지 않게

    def keep(self, result, session):
        for item in (result or {}).get("result", ()):
            script = self.by_id.get((session, item["scriptId"])) or self.shared.get((item["url"], item["scriptId"]))
            if script and item["functions"]:
                script.add(item["functions"])

    def on_Runtime_exceptionThrown(self, event, session):
        self.uncaught.append((event["exceptionDetails"], session, dict((f["scriptId"], self.by_id.get((session, f["scriptId"])))
                              for f in (event["exceptionDetails"].get("stackTrace") or {}).get("callFrames", ()))))
        del self.uncaught[:-20]

    def error_text(self, item):
        """처리되지 않은 오류를 브라우저 콘솔과 같은 모양의 글로. 자리는 원본의 줄로 바꿉니다."""
        details, _, scripts = item
        thrown = details.get("exception") or {}
        text = thrown.get("description") or "Error: %s" % thrown.get("value", details.get("text", ""))
        frames = (details.get("stackTrace") or {}).get("callFrames")
        if not frames:
            return text
        rows = [re.split(r"\n\s+at ", text)[0][:1000]]
        for f in frames:
            script, place, name = scripts.get(f["scriptId"]), None, f["functionName"]
            if script and script.source is not None:
                script.prepare()
                line = f["lineNumber"] - script.first_line
                if 0 <= line < len(script.starts):
                    place = script.place(script.starts[line] + f["columnNumber"] - (script.first_column if not line else 0))
                name = script.original_name(name, *place[:2]) if place else name
            url, line, column = place or (place_of(f["url"]), f["lineNumber"] + 1, f["columnNumber"])
            if place and script.points is not None:      # 줄이 원본의 것임을 알 수 있게, 서버 주소를 뗀 경로로 적습니다.
                url = re.sub(r"^https?://[^/]+/", "", url)
            rows.append("    at %s (%s:%d:%d)" % (name, url, line, column + 1) if name else "    at %s:%d:%d" % (url, line, column + 1))
        return "\n".join(rows)

    def run(self):
        next_take, next_save = clock() + self.pause, clock() + SAVE_EVERY
        while not self.finished():
            self.pump(max(0.01, min(0.3, next_take - clock())))
            if clock() >= next_take:
                self.take()
                next_take = clock() + self.pause
            if clock() >= next_save:
                self.save_safely()
                next_save = clock() + SAVE_EVERY
        # 멈추라고 했을 때: 마지막 기록을 꺼냅니다.
        self.pump_until(lambda: not self.taking, ANSWER_WAIT)
        self.taking.clear()
        self.take()
        self.pump_until(lambda: not self.taking, ANSWER_WAIT)

    # 저장

    def collect(self, ended):
        calls, lines = {}, {}
        for script in self.scripts.values():
            if not script.ran or script.source is None:
                continue
            for *key, count in script.functions():
                calls[tuple(key)] = calls.get(tuple(key), 0) + count
            for path, found in script.lines().items():
                to = lines.setdefault(path, {})
                for line, ran in found.items():
                    to[line] = to.get(line, False) or ran
        lines = {path: found for path, found in lines.items() if any(found.values())}
        rows = [((path, "<module>", 1, 0, 1, True), 1) for path in sorted(lines)] + sorted(calls.items())
        return {
            "format": "vibe-tracker-run", "version": 1, "language": "javascript", "command": place_of(self.url), "commit": self.commit,
            "browser": re.sub(r"/(\d+).*", r" \1", self.browser), "started_at": self.started_at, "seconds": round(clock() - self.started, 3), "ended": ended,
            "functions": [{"path": p, "name": name, "line": line, "column": column, "end": end, **({} if exact else {"rough": True})}
                          for (p, name, line, column, end, exact), _ in rows],
            "stats": [{"f": n, "calls": count} for n, (_, count) in enumerate(rows)],
            "skipped": {path: joined(sorted(line for line, ran in found.items() if not ran)) for path, found in sorted(lines.items())},
            "uncaught": [self.error_text(item) for item in self.uncaught],
        }

    def save(self, ended=False):
        part = "%s.part" % self.out
        with open(part, "w", encoding="utf-8") as f:
            json.dump(self.collect(ended), f)
        os.replace(part, self.out)

    def save_safely(self, ended=False):
        try:
            self.save(ended)
            return True
        except Exception as exc:    # 중간 저장이 안 돼도 기록은 이어 갑니다.
            say("저장하지 못했습니다: %s" % exc)
            return False


def joined(lines):
    """[3, 4, 5, 9] → [[3, 5], [9, 9]]"""
    out = []
    for line in lines:
        if out and line == out[-1][1] + 1:
            out[-1][1] = line
        else:
            out.append([line, line])
    return out


def git_head():
    try:
        done = subprocess.run(["git", "rev-parse", "HEAD"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
        return done.stdout.decode().strip()
    except Exception:
        return ""


def close_browser(process, recorder):
    try:
        if recorder:
            recorder.send("Browser.close")
        process.wait(5)
    except (Closed, subprocess.TimeoutExpired):
        pass
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main():
    parser = argparse.ArgumentParser(prog="vibe_record_web.py", description="브라우저 화면이 실행한 함수를 기록합니다 (Vibe Tracker 워크플로 맵용)")
    parser.add_argument("-o", "--out", help="기록 파일 (기본: 지금 폴더의 vibe_run_*.json)")
    parser.add_argument("--profile", help="브라우저 프로필 폴더. 로그인을 남겨 두고 다시 쓸 때 (기본: 빈 프로필을 쓰고 지움)")
    parser.add_argument("--browser", help="브라우저 실행 파일 (기본: 이 PC 의 크롬 · 엣지 · 크로미엄 · 브레이브)")
    parser.add_argument("--browser-option", action="append", default=[], metavar="옵션", help="브라우저에 넘길 옵션. 예: --browser-option=--headless=new")
    parser.add_argument("url", help="기록할 화면의 주소. 예: http://localhost:5173")
    options = parser.parse_args()

    url = options.url if re.match(r"(?:https?|file)://", options.url) else "http://" + options.url
    path = options.browser or find_browser()
    if not path:
        parser.error("크롬 · 엣지 · 크로미엄 · 브레이브를 찾지 못했습니다. --browser 로 실행 파일을 알려 주세요.")
    name = re.sub(r"\W+", "_", urlsplit(url).netloc.rpartition("@")[2]).strip("_") or "web"
    out = options.out or "vibe_run_%s_%s.json" % (name, time.strftime("%Y%m%d-%H%M%S"))
    try:
        with open(out, "a", encoding="utf-8"):       # 저장할 수 없는 폴더라면 브라우저를 띄우기 전에 알 수 있게
            pass
    except OSError as exc:
        parser.error("기록 파일을 만들 수 없습니다: %s" % exc)

    profile = os.path.abspath(options.profile) if options.profile else tempfile.mkdtemp(prefix="vibe_record_")
    process = recorder = None
    saved = False
    try:
        process, address = start_browser(path, profile, options.browser_option)
        recorder = Recorder(WebSocket(address), url, out)

        def on_stop(number, frame):
            recorder.stop = True
            signal.signal(number, signal.SIG_DFL)       # 한 번 더 누르면 바로 끝냅니다.
        for number in (signal.SIGINT, signal.SIGTERM):
            signal.signal(number, on_stop)
        try:
            recorder.start()
            say("기록을 시작합니다. 새로 뜬 창에서 화면을 쓰세요. 다 쓰면 창을 닫거나 여기서 Ctrl+C 를 누르세요.")
            recorder.run()
        except Closed:
            pass
        saved = recorder.save_safely(ended=True)
    except KeyboardInterrupt:
        say("시작하기 전에 멈췄습니다.")
    except (RuntimeError, OSError, Closed) as exc:
        say(str(exc) or "브라우저와 연결하지 못했습니다.")
    finally:
        if process:
            close_browser(process, recorder)
        if not options.profile:
            for _ in range(20):       # 브라우저의 남은 프로세스가 마저 끝나며 파일을 쓰는 사이에는 다 지워지지 않습니다.
                shutil.rmtree(profile, ignore_errors=True)
                if not os.path.exists(profile):
                    break
                time.sleep(0.1)
        if not saved and os.path.exists(out) and not os.path.getsize(out):
            os.remove(out)
    if saved:
        say("저장했습니다: %s" % os.path.abspath(out))
        if not any(s.calls for s in recorder.scripts.values()):
            say("실행된 함수가 없습니다. 주소가 맞는지 확인하세요.")
    sys.exit(0 if saved else 1)


if __name__ == "__main__":
    main()
