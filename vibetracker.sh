#!/bin/sh
# Vibe Tracker 를 백그라운드로 켜고 브라우저로 엽니다. 터미널을 닫아도 계속 돕니다 (Linux · macOS).
# install.py 가 zsh · bash 에 vibetracker 라는 이름으로 등록합니다.
#   vibetracker [--port 9000 --local ...]   켜기 (옵션은 vibe_tracker_app.py 와 같음)
#   vibetracker restart                     껐다가 지난번과 같은 옵션으로 다시 켜기 (옵션을 적으면 그 옵션으로)
#   vibetracker stop                        끄기
#   vibetracker log                         기록 보기 (Ctrl+C 로 나옴)

app=$(cd "$(dirname "$0")" && pwd)
python=${VIBE_TRACKER_PYTHON:-python3}   # 패키지를 설치한 파이썬. 다른 가상 환경이 켜져 있어도 이것을 씁니다.
data=${VIBE_TRACKER_DATA_DIR:-$app/.vibe_tracker_data}
log=$data/server.log
pidfile=$data/server.pid
options=$data/server.options   # 마지막으로 켠 옵션. 한 줄에 하나씩

open_page() {   # SSH 로 접속했거나 화면이 없으면 열지 않습니다.
  url=$(grep -ao 'http://localhost:[0-9]*' "$log" | tail -n 1)
  [ -n "$url" ] && [ -z "$SSH_CONNECTION" ] || return 0
  if [ "$(uname)" = Darwin ]; then
    open "$url"
  elif [ -n "$DISPLAY$WAYLAND_DISPLAY" ] && command -v xdg-open > /dev/null; then
    nohup xdg-open "$url" > /dev/null 2>&1 < /dev/null &
  fi
}

# 적어 둔 번호가 지금도 Vibe Tracker 인지 봅니다. 다시 부팅하면 다른 프로그램의 번호일 수 있습니다.
pid=$(cat "$pidfile" 2> /dev/null)
if [ -n "$pid" ] && ! ps -p "$pid" -o command= 2> /dev/null | grep -q vibe_tracker_app.py; then pid=; fi

stop_server() {   # 다 꺼지면 참. $1: 기다리는 시간 (0.2초의 몇 배)
  tries=0
  kill "$pid" 2> /dev/null
  while kill -0 "$pid" 2> /dev/null && [ $tries -lt "$1" ]; do sleep 0.2; tries=$((tries + 1)); done
  ! kill -0 "$pid" 2> /dev/null
}

restarted=
case "$1" in
  -h | --help)
    sed -n '2,7s/^# *//p' "$0"
    echo
    exec "$python" "$app/vibe_tracker_app.py" --help ;;
  log)
    if [ ! -f "$log" ]; then echo "아직 기록이 없습니다."; exit 1; fi
    exec tail -n 40 -f "$log" ;;
  stop)
    if [ -z "$pid" ]; then echo "백그라운드로 켜진 Vibe Tracker 가 없습니다."; exit 0; fi
    if stop_server 50; then echo "Vibe Tracker 를 껐습니다."; else echo "하던 일을 마치면 꺼집니다."; fi
    exit 0 ;;
  restart)
    shift
    if [ $# -eq 0 ] && [ -f "$options" ]; then
      while IFS= read -r option; do set -- "$@" "$option"; done < "$options"
    elif [ $# -eq 0 ] && [ -n "$pid" ]; then   # 옵션을 적어 두지 않던 버전으로 켠 것
      set -f
      set -- $(ps -p "$pid" -o args= | sed 's/.*vibe_tracker_app\.py *//')
      set +f
    fi
    if [ -n "$pid" ]; then
      if ! stop_server 150; then echo "하던 일이 아직 끝나지 않아 다시 켜지 못했습니다. 잠시 뒤 다시 해 주세요."; exit 1; fi
      restarted=1
      pid=
    fi ;;
esac

if [ -n "$pid" ]; then
  echo "이미 켜져 있습니다. 다시 켜려면 vibetracker restart 를 쓰세요. 옵션도 바꿀 수 있습니다."
  grep -a 'PC:' "$log" | tail -n 2
  open_page
  exit 0
fi

mkdir -p "$data" && cd "$app" || exit 1
rm -f "$log"
(umask 077; : > "$log")   # --pw 로 정한 비밀번호가 기록에 남으므로 나만 읽게 합니다.
nohup "$python" vibe_tracker_app.py "$@" >> "$log" 2>&1 < /dev/null &
pid=$!
echo "$pid" > "$pidfile"
tries=0
while kill -0 "$pid" 2> /dev/null && ! grep -qa 'Uvicorn running' "$log" && [ $tries -lt 75 ]; do sleep 0.2; tries=$((tries + 1)); done
if ! kill -0 "$pid" 2> /dev/null; then
  rm -f "$pidfile"
  echo "켜지 못했습니다:"
  tail -n 8 "$log"
  exit 1
fi
rm -f "$options"
(umask 077; for option in "$@"; do printf '%s\n' "$option"; done > "$options")   # 여기에도 비밀번호가 들어갈 수 있습니다.
grep -av '^INFO' "$log"
echo "백그라운드에서 돌고 있습니다. 다시 켜기: vibetracker restart   끄기: vibetracker stop   기록: vibetracker log"
[ -n "$restarted" ] || open_page   # 다시 켰을 때는 열어 둔 화면을 그대로 쓰면 됩니다.
