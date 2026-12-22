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

green= red= yellow= bold= dim= off=   # Colors only in a terminal
if [ -t 1 ] && [ -z "$NO_COLOR" ] && [ "$TERM" != dumb ]; then
  esc=$(printf '\033')
  green="$esc[1;32m" red="$esc[1;31m" yellow="$esc[1;33m" bold="$esc[1m" dim="$esc[2m" off="$esc[0m"
fi

say() { printf '\n%s\n' "$1$2$off"; }   # The state in one line. $1: color, $2: text

show_update() {   # Tell about a newer version, if the app found one when it started. $1: how long to wait for that, in steps of 0.2 s
  tries=0
  while [ $tries -lt "$1" ] && ! grep -qa '^Update check:' "$log"; do sleep 0.2; tries=$((tries + 1)); done
  update=$(grep -a '^Update check:' "$log" | tail -n 1 | sed -n 's/^Update check: \(.*\) is available/\1/p')
  [ -n "$update" ] || return 0
  printf '%s\n' "$yellow⬆ Update available: $update$off"
  echo "  To install it, click the notice at the top of the page."
}

show_status() {   # The addresses the app printed when it last started, and the commands
  echo
  # An update from the page restarts the app in the same log, so keep only what follows the last start.
  awk '/^This PC:/ && done { text = ""; done = 0 } /Uvicorn running/ { done = 1 }
       !done && !/^INFO/ && !/^Update check:/ { text = text "  " $0 "\n" } END { printf "%s", text }' "$log" |
    sed "s|^\(  This PC: *\)\(http.*\)|\1$bold\2$off|"
  printf '\n%s' "$dim"
  echo "  vibetracker restart   restart it (you can give new options)"
  echo "  vibetracker stop      stop it"
  echo "  vibetracker log       show the log"
  printf '%s\n' "$off"
}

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
    if [ -z "$pid" ]; then say "$yellow" "■ Vibe Tracker is not running"; echo; exit 0; fi
    if stop_server 50; then say "$yellow" "■ Vibe Tracker has stopped"; else say "$yellow" "… Vibe Tracker will stop when it finishes its current work"; fi
    echo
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
      if ! stop_server 150; then say "$red" "✘ Could not restart: Vibe Tracker is still finishing its current work. Try again in a moment."; echo; exit 1; fi
      restarted=1
      pid=
    fi ;;
esac

if [ -n "$pid" ]; then
  say "$green" "✔ Vibe Tracker is already running"
  show_update 0
  show_status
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
  say "$red" "✘ Vibe Tracker could not start"
  echo
  tail -n 8 "$log"
  exit 1
fi
rm -f "$options"
(umask 077; for option in "$@"; do printf '%s\n' "$option"; done > "$options")   # This can hold the password too.
if ! grep -qa 'Uvicorn running' "$log"; then say "$yellow" "… Vibe Tracker is still starting. Open the page in a moment."
elif [ -n "$restarted" ]; then say "$green" "✔ Vibe Tracker has restarted"
else say "$green" "✔ Vibe Tracker is running"; fi
show_update 15
show_status
[ -n "$restarted" ] || open_page   # After a restart, the page that is already open still works.
