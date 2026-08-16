#!/bin/bash
# Double-click / .app entry: start the extra display and connect to the Kindle.
set -euo pipefail
REPO="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$REPO"
if [ ! -x "$REPO/.venv/bin/python3" ]; then
  echo "Python venv missing. In Terminal:"
  echo "  cd \"$REPO\" && python3 -m venv .venv && .venv/bin/pip install -r mac/requirements.txt && make -C mac"
  read -r -p "Press Return to close…"
  exit 1
fi
export COPYFILE_DISABLE=1
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
exec "$REPO/.venv/bin/python3" -u "$REPO/mac/kindle_display.py" "$@"
