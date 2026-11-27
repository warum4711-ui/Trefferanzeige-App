#!/bin/bash
# Startet die Zentrale und öffnet die Oberfläche im Vollbild (Display an der Zentrale).
#   ./start.sh                      -> Zentrale + Browser
#   ./start.sh --ohne-browser       -> nur Zentrale (Bedienung per Tablet)
#   ./start.sh --lokal 1            -> Kamera dieses Pi zusätzlich als Stand 1
cd "$(dirname "$0")"
BROWSER_START=1
ARGS=()
for a in "$@"; do
  if [ "$a" = "--ohne-browser" ]; then BROWSER_START=0; else ARGS+=("$a"); fi
done
python3 zentrale.py "${ARGS[@]}" > zentrale_log.txt 2>&1 &
[ $BROWSER_START = 1 ] || exit 0
for i in $(seq 1 30); do
  curl -s http://localhost:8080/ > /dev/null && break
  sleep 1
done
BROWSER=$(command -v chromium-browser || command -v chromium)
"$BROWSER" --kiosk --noerrdialogs --disable-infobars --incognito \
  --disable-pinch --overscroll-history-navigation=0 --touch-events=enabled \
  http://localhost:8080 &
