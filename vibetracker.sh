#!/bin/sh
# Start Vibe Tracker in the background and open it in the browser. It keeps running after the terminal closes (Linux, macOS).
# install.py adds this script to zsh and bash as the vibetracker command.
#   vibetracker [--port 9000 --local ...]   start (same options as vibe_tracker_app.py)
#   vibetracker restart                     stop, then start with the options used last time (or with the ones you give)
#   vibetracker stop                        stop the app
#   vibetracker log                         follow the log (Ctrl+C to leave)

app=$(cd "$(dirname "$0")" && pwd)
python=${VIBE_TRACKER_PYTHON:-python3}   # The Python that has the packages. Used even when another virtual environment is active.
data=${VIBE_TRACKER_DATA_DIR:-$app/.vibe_tracker_data}
log=$data/server.log
pidfile=$data/server.pid
options=$data/server.options   # The options used last time, one per line

open_page() {   # Does nothing over SSH or without a display.
  url=$(grep -ao 'http://localhost:[0-9]*' "$log" | tail -n 1)
  [ -n "$url" ] && [ -z "$SSH_CONNECTION" ] || return 0
  if [ "$(uname)" = Darwin ]; then
    open "$url"
  elif [ -n "$DISPLAY$WAYLAND_DISPLAY" ] && command -v xdg-open > /dev/null; then
    nohup xdg-open "$url" > /dev/null 2>&1 < /dev/null &
  fi
}

# Check that the saved process ID is still Vibe Tracker. After a reboot it can belong to another program.
pid=$(cat "$pidfile" 2> /dev/null)
if [ -n "$pid" ] && ! ps -p "$pid" -o command= 2> /dev/null | grep -q vibe_tracker_app.py; then pid=; fi

stop_server() {   # True once it has stopped. $1: how long to wait, in steps of 0.2 s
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
    if [ ! -f "$log" ]; then echo "There is no log yet."; exit 1; fi
    exec tail -n 40 -f "$log" ;;
  stop)
    if [ -z "$pid" ]; then echo "Vibe Tracker is not running in the background."; exit 0; fi
    if stop_server 50; then echo "Vibe Tracker has stopped."; else echo "It will stop when it finishes its current work."; fi
    exit 0 ;;
  restart)
    shift
    if [ $# -eq 0 ] && [ -f "$options" ]; then
      while IFS= read -r option; do set -- "$@" "$option"; done < "$options"
    elif [ $# -eq 0 ] && [ -n "$pid" ]; then   # Started by a version that did not save the options
      set -f
      set -- $(ps -p "$pid" -o args= | sed 's/.*vibe_tracker_app\.py *//')
      set +f
    fi
    if [ -n "$pid" ]; then
      if ! stop_server 150; then echo "Could not restart, because it is still finishing its current work. Try again in a moment."; exit 1; fi
      restarted=1
      pid=
    fi ;;
esac

if [ -n "$pid" ]; then
  echo "Vibe Tracker is already running. To restart it, with new options if you like, use vibetracker restart."
  grep -aE 'PCs?:' "$log" | tail -n 2
  open_page
  exit 0
fi

mkdir -p "$data" && cd "$app" || exit 1
rm -f "$log"
(umask 077; : > "$log")   # The log holds the --pw password, so only you may read it.
nohup "$python" vibe_tracker_app.py "$@" >> "$log" 2>&1 < /dev/null &
pid=$!
echo "$pid" > "$pidfile"
tries=0
while kill -0 "$pid" 2> /dev/null && ! grep -qa 'Uvicorn running' "$log" && [ $tries -lt 75 ]; do sleep 0.2; tries=$((tries + 1)); done
if ! kill -0 "$pid" 2> /dev/null; then
  rm -f "$pidfile"
  echo "Could not start:"
  tail -n 8 "$log"
  exit 1
fi
rm -f "$options"
(umask 077; for option in "$@"; do printf '%s\n' "$option"; done > "$options")   # This can hold the password too.
grep -av '^INFO' "$log"
echo "Running in the background. Restart: vibetracker restart   Stop: vibetracker stop   Log: vibetracker log"
[ -n "$restarted" ] || open_page   # After a restart, the page that is already open still works.
