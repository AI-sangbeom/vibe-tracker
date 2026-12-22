#!/usr/bin/env python3
"""
Vibe Tracker — 저장소의 이슈 · 커밋 · 기능을 한눈에 보는 웹 앱
실행 방법:
  python vibe_tracker_app.py                            # 이 PC 에서만 (포트 8000)
  python vibe_tracker_app.py --port 9000                # 같은 네트워크의 다른 PC 에서도 접속 (비밀번호 없음)
  python vibe_tracker_app.py --port 9000 --pw 비밀번호   # 다른 PC 에서 접속할 때 비밀번호를 물음 (이번 실행에만)
  python vibe_tracker_app.py --port 9000 --local        # 포트를 바꾸고 이 PC 에서만

이 파일은 앱을 만들고 켜는 일만 합니다. 기능은 tracker/ 에 있습니다 (tracker/__init__.py 에 모듈 목록).
시험: python -m unittest discover -s tests

--reload 로 띄우지 마세요. uvicorn 이 .vibe_tracker_data/repos 안의 .py 까지 감시해서, 동기화가 새 커밋을 받는 순간
서버가 다시 시작되고 그 동기화가 끊깁니다. .py 를 고쳤으면 직접 다시 실행합니다 (static/ 은 새로고침만 하면 됨).
"""

from __future__ import annotations

import argparse
import asyncio
import socket
import sys
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from tracker import app_update, config, update_check
from tracker.database import init_db
from tracker.repo_sync import auto_sync_loop, release_interrupted_syncs
from tracker.routes import FreshStaticFiles, router
from tracker.security import get_access_password, install_log_masking, require_password_from_other_pcs


@asynccontextmanager
async def lifespan(app: FastAPI):
    install_log_masking()
    init_db()
    task = asyncio.create_task(auto_sync_loop(release_interrupted_syncs()))
    yield
    task.cancel()


app = FastAPI(title="Vibe Tracker", lifespan=lifespan)
app.middleware("http")(require_password_from_other_pcs)
app.include_router(router)
app.mount("/static", FreshStaticFiles(directory=config.STATIC_DIR), name="static")


@app.exception_handler(RequestValidationError)
async def hide_input_in_validation_error(request: Request, exc: RequestValidationError):
    """기본 응답은 보낸 본문을 되돌려 주므로, 그 안의 토큰이 나가지 않게 위치와 이유만 남깁니다."""
    return JSONResponse(
        status_code=422,
        content={"detail": [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]},
    )


def read_password(text: str) -> str:
    if not text.strip():
        raise argparse.ArgumentTypeError("The password is empty. To run without a password, leave out --pw.")
    return text.strip()


def read_arguments(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Vibe Tracker")
    parser.add_argument("--port", type=int, help="port. If given, other PCs on the network can connect too (default: 8000, this PC only)")
    parser.add_argument("--local", action="store_true", help="allow only this PC, even with --port")
    parser.add_argument("--pw", type=read_password, metavar="PASSWORD",
                        help="password to ask other PCs for (this run only). Without it, none is asked")
    args = parser.parse_args(argv)
    if args.port is None:   # 포트를 정하지 않으면 다른 PC 에 열지 않습니다.
        args.port, args.local = 8000, True
    return args


def get_lan_address() -> str:
    """다른 PC 에서 접속할 주소. UDP 소켓은 연결만 정하고 실제로 보내지는 않습니다."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return "IP-of-this-PC"


if __name__ == "__main__":
    import uvicorn

    args = read_arguments()
    config.CHOSEN_PASSWORD = args.pw or ""

    print(f"This PC:    http://localhost:{args.port}")
    if args.local:
        print("Other PCs:  off (to allow them, give --port and leave out --local)"
              + ("\n            --pw has no effect here." if args.pw else ""), flush=True)
    else:
        password = get_access_password()
        print(f"Other PCs:  http://{get_lan_address()}:{args.port}   "
              + (f"(any user name, password: {password})" if password else "(no password)"), flush=True)
        if not password:
            print("            Anyone on the network can read the code, change settings and delete repositories. "
                  "To prevent this, add --pw PASSWORD or --local.", flush=True)
    # uvicorn.run 과 같습니다. 업데이트한 뒤 서버를 끝내고 다시 켤 수 있게 서버를 직접 만듭니다.
    app_update.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1" if args.local else "0.0.0.0", port=args.port))
    threading.Thread(target=update_check.announce, daemon=True).start()   # GitHub 의 답을 기다리느라 늦게 켜지지 않게
    try:
        app_update.server.run()
    except KeyboardInterrupt:
        sys.exit(0)
    if not app_update.server.started:
        sys.exit(3)
    if app_update.restart_wanted:
        print("Starting again with the new version.", flush=True)
        app_update.restart()
