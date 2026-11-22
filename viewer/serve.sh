#!/usr/bin/env bash
# Serve the viewer on 127.0.0.1 only. Prints the URL, then stays in the foreground.
# Starts at port 18780 and steps up if that port is taken. Does not install a service.
set -euo pipefail
cd "$(dirname "$0")"
port=18780
while true; do
  if python3 -c 'import socket, sys
s = socket.socket()
try:
    s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    s.close()
' "$port"; then
    break
  fi
  port=$((port + 1))
  if [[ "$port" -gt 18800 ]]; then
    echo "no free port from 18780 to 18800" >&2
    exit 1
  fi
done
echo "http://127.0.0.1:${port}/"
exec python3 -m http.server "$port" --bind 127.0.0.1
