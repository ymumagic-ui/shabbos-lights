#!/bin/bash
# Installs Shabbos Lights on a Raspberry Pi (or any Debian/Ubuntu computer)
# and sets it to start automatically, including after a power outage.
# Run from inside the shabbos-lights folder:   bash install.sh
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="$(whoami)"
echo "Installing Shabbos Lights in $DIR ..."
sudo apt-get update -qq
sudo apt-get install -y -qq python3-venv python3-pip
python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install -q --upgrade pip
"$DIR/venv/bin/pip" install -q -r "$DIR/requirements.txt"

sudo tee /etc/systemd/system/shabbos-lights.service > /dev/null <<UNIT
[Unit]
Description=Shabbos Lights
Wants=network-online.target
After=network-online.target time-sync.target

[Service]
User=$USER_NAME
WorkingDirectory=$DIR
Environment=DATA_FILE=$DIR/data.json
ExecStartPre=/bin/sleep 10
ExecStart=$DIR/venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 80
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now shabbos-lights
sleep 15
if systemctl is-active --quiet shabbos-lights; then
  echo
  echo "Done! On your phone (same Wi-Fi), open:  http://$(hostname).local"
  echo "   or:  http://$(hostname -I | awk '{print $1}')"
else
  echo "Something went wrong. Details:"
  sudo journalctl -u shabbos-lights -n 30 --no-pager
fi
