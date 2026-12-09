#!/bin/bash
# Makes the ball tracker start by itself when the Pi boots.
# Run it once on the Pi, from this folder, WITHOUT sudo:   bash install_service.sh
set -e

if [ "$(id -u)" -eq 0 ]; then
    echo "Run this without sudo (it asks for sudo itself when it needs it)."
    exit 1
fi

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$(command -v python3)"

# A shortcut without a space in its name, because "Ball Tracker" has a space
ln -sfn "$HERE" "$HOME/tracker"

printf '[Unit]\nDescription=Ball balancer\n\n[Service]\nUser=%s\nWorkingDirectory=%s/tracker\nExecStart=%s %s/tracker/ball_tracker.py\nKillSignal=SIGINT\nRestart=on-failure\nRestartSec=5\nStandardOutput=null\n\n[Install]\nWantedBy=multi-user.target\n' \
    "$USER" "$HOME" "$PYTHON" "$HOME" | sudo tee /etc/systemd/system/ball-tracker.service > /dev/null

sudo systemctl daemon-reload
sudo systemctl enable --now ball-tracker

echo
systemctl --no-pager status ball-tracker | head -n 12
echo
echo "Done. The tracker is running now and will start at every boot."
echo "  Watch the log:       journalctl -u ball-tracker -f"
echo "  Stop it (to run scripts by hand):   sudo systemctl stop ball-tracker"
echo "  Turn autostart off:  sudo systemctl disable ball-tracker"
