#!/bin/sh
# Control the monthly refresh (a systemd user timer that runs refresh.sh).
#
#   ./timer.sh on       install and switch on (1st of each month, about 09:00;
#                       if the machine was off then, it runs at the next login)
#   ./timer.sh off      switch off
#   ./timer.sh run      run a refresh now and show its output
#   ./timer.sh status   is it on, when is the next run, how did the last run go
#   ./timer.sh log      output of earlier runs
#
# "on" remembers the python3 that is active when you call it, so run it from the
# environment that has the packages in requirements.txt installed.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
UNITS=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
NAME=finance-refresh

case "${1:-status}" in
on)
    python3 -c "import pandas, yfinance, openpyxl, requests" ||
        { echo "This python3 lacks the packages in requirements.txt; activate the right environment first." >&2; exit 1; }
    mkdir -p "$UNITS"
    cat > "$UNITS/$NAME.service" <<EOF
[Unit]
Description=Refresh Finance data and push to GitHub (updates the Pages site)
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
Environment=PATH=$(dirname "$(command -v python3)"):/usr/local/bin:/usr/bin:/bin
ExecStart=$HERE/refresh.sh
EOF
    cat > "$UNITS/$NAME.timer" <<EOF
[Unit]
Description=Monthly Finance data refresh

[Timer]
OnCalendar=*-*-01 09:00
Persistent=true
RandomizedDelaySec=10min

[Install]
WantedBy=timers.target
EOF
    systemctl --user daemon-reload
    systemctl --user enable --now "$NAME.timer"
    "$0" status
    ;;
off)
    systemctl --user disable --now "$NAME.timer"
    echo "Monthly refresh is off."
    ;;
run)
    if [ -f "$UNITS/$NAME.service" ]; then
        systemctl --user start "$NAME.service" || true
        journalctl --user -u "$NAME.service" --no-pager -o cat -n 40
    else
        "$HERE/refresh.sh"
    fi
    ;;
status)
    if systemctl --user is-enabled --quiet "$NAME.timer" 2>/dev/null; then
        echo "Monthly refresh is on."
        systemctl --user list-timers "$NAME.timer" --no-pager | sed -n 1,2p
    else
        echo "Monthly refresh is off."
    fi
    echo "Last run: $(systemctl --user show "$NAME.service" -p Result --value 2>/dev/null || echo never)" \
         "$(systemctl --user show "$NAME.service" -p InactiveEnterTimestamp --value 2>/dev/null)"
    ;;
log)
    journalctl --user -u "$NAME.service" --no-pager -o cat -n 200
    ;;
*)
    sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac
