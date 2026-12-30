#!/usr/bin/env bash
# Run under xvfb-run with the installed wheel.
set -euo pipefail
out=$(realpath "$1")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
django-admin startproject library
cd library
sed -i 's/django.db.backends.sqlite3/django_sqlite_backend/' library/settings.py
cat >>library/settings.py <<'PY'
DATABASES["default"]["OPTIONS"] = {"timeout": 1}
SQLITE_LOCK_RETRY_INTERVAL = 1
PY
uv run python manage.py migrate --no-input -v 0
cat > "$work/bashrc" <<'RC'
PS1='\[\e[1;36m\]\W \[\e[1;32m\]$\[\e[0m\] '
export PYTHON_BASIC_REPL=1
RC

send() {
    xdotool type --delay 1 -- "$1"
    xdotool key Return
}

wait_for() {
    until grep -aqF "$1" "$work/terminal.log"; do
        if ! kill -0 "$term" 2>/dev/null || grep -aq Traceback "$work/terminal.log"; then
            cat "$work/terminal.log"
            exit 1
        fi
        sleep 0.05
    done
}

xterm -u8 +lc -fa 'DejaVu Sans Mono' -fs 13 -geometry 84x12 -b 20 \
    -fg '#e2e8f0' -bg '#101923' -xrm 'XTerm*color10: #75d8a6' \
    -xrm 'XTerm*color14: #63d7ed' -xrm 'XTerm*color3: #f5cc72' \
    -e script -qefc "bash --rcfile $work/bashrc -i" "$work/terminal.log" &
term=$!
window=$(xdotool search --sync --onlyvisible --pid "$term" | head -1)
xdotool windowfocus "$window"
send 'uv run python manage.py shell -v 0'
wait_for '>>>'
# Hold a real write lock through the first failed INSERT. Release it on
# the diagnostic so the same ORM call can finish without a second write.
coproc writer { sqlite3 db.sqlite3; }
echo 'BEGIN IMMEDIATE; SELECT 1;' >&"${writer[1]}"
read -r ready <&"${writer[0]}"
test "$ready" = 1
send 'Group.objects.create(name="Editors")'
wait_for 'DB holders:'
echo 'COMMIT;' >&"${writer[1]}"
wait_for '<Group: Editors>'
import -window "$window" "$out/retry.png"
xdotool key ctrl+l
send 'from django.db import connection, connections'
send 'type(connections["default"])'
send 'Group.objects.count()'
send 'original = connection.connection'
send 'connection.close()'
send 'Group.objects.all()'
wait_for '<QuerySet [<Group: Editors>]>'
send 'original is connection.connection'
wait_for 'True'
import -window "$window" "$out/reuse.png"
xdotool key ctrl+l
send 'from django_sqlite_backend.base import close_idle_connections'
send 'connection.close()'
send 'close_idle_connections()'
send 'Group.objects.get(name="Editors").pk'
send 'connection.connection is original'
wait_for 'False'
send 'Group.objects.filter(name="Editors").count()'
send 'Group.objects.get(name="Editors").name'
wait_for "'Editors'"
import -window "$window" "$out/reopen.png"
send 'exit()'
send 'exit'
wait "$term"
test "$(sqlite3 db.sqlite3 'SELECT count(*) FROM auth_group')" = 1
