#!/bin/bash
# Run after copying in a newer version of the app files.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
"$DIR/venv/bin/pip" install -q -r "$DIR/requirements.txt"
sudo systemctl restart shabbos-lights
echo "Updated and restarted."
