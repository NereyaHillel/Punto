#!/usr/bin/env bash
# Dry run of deploy/setup.sh in a fresh Ubuntu 24.04 container (Docker): run it twice
# and check the second run changed nothing; then check a failed stage signals failure.
# Takes several minutes (it installs packages and builds the app). Run from anywhere.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"

docker run --rm -v "$repo":/src:ro -e PUNTO_SRC=/src -e PUNTO_DRY=1 ubuntu:24.04 bash -c '
set -euo pipefail
fail() { echo "FAIL: $*" >&2; exit 1; }
assert_contains() { grep -q -- "$2" "$1" || fail "$1 lacks: $2"; }
assert_mode() { [ "$(stat -c %a "$2")" = "$1" ] || fail "$2 mode is not $1"; }

# A stand-in for CloudFormation'"'"'s cfn-signal: records how it was called.
cat > /usr/local/bin/cfn-signal <<EOF
#!/bin/sh
echo "\$@" >> /tmp/cfn-signal.log
EOF
chmod +x /usr/local/bin/cfn-signal
export CFN_STACK=punto CFN_RESOURCE=PuntoInstance CFN_REGION=eu-north-1

bash /src/deploy/setup.sh > /tmp/run1.log 2>&1 || { tail -40 /tmp/run1.log; fail "run 1 failed"; }
grep -q "== 15" /tmp/run1.log || fail "run 1 did not reach stage 15"
grep -q "== 11 map tools" /tmp/run1.log || fail "run 1 had no map tools stage"
grep -q "== 12 walking engine" /tmp/run1.log || fail "run 1 had no walking stage"
grep -q -- "-e 0" /tmp/cfn-signal.log || fail "run 1 did not signal success"
for f in /opt/punto/services/transit/.env /opt/punto/services/assistant/.env /opt/langfuse/.env; do
  cp "$f" "/tmp/$(echo "$f" | tr / _)"
done

bash /src/deploy/setup.sh > /tmp/run2.log 2>&1 || { tail -40 /tmp/run2.log; fail "run 2 failed"; }
for f in /opt/punto/services/transit/.env /opt/punto/services/assistant/.env /opt/langfuse/.env; do
  cmp -s "$f" "/tmp/$(echo "$f" | tr / _)" || fail "run 2 changed $f"
done

assert_mode 600 /opt/punto/services/transit/.env
assert_mode 600 /opt/langfuse/.env
assert_contains /etc/systemd/system/punto-web.service "CAP_NET_BIND_SERVICE"
assert_contains /etc/systemd/system/punto-transit.service "WantedBy=multi-user.target"
assert_contains /etc/systemd/system/punto-timetable.timer "05:30:00 Asia/Jerusalem"
assert_contains /etc/systemd/system/punto-map.timer "*-*-01 04:00:00 Asia/Jerusalem"
assert_contains /etc/systemd/system/punto-map.timer "OnBootSec=10min" # a server that never ran it
assert_contains /etc/systemd/system/punto-map.service "MAP_DIR=/var/lib/punto/map"
assert_contains /etc/systemd/system/punto-web.service "MAP_DIR=/var/lib/punto/map"
/usr/local/bin/pmtiles version 2>&1 | grep -q "1.31.2" || fail "the pmtiles CLI 1.31.2 is not installed"
[ "$(stat -c %U /var/lib/punto/map)" = ubuntu ] || fail "/var/lib/punto/map is not owned by ubuntu"
assert_contains /etc/systemd/system/punto-walking.timer "*-*-02 03:00:00 Asia/Jerusalem"
assert_contains /etc/systemd/system/punto-walking.timer "OnBootSec=15min"
assert_contains /etc/systemd/system/punto-walking.service "OnSuccess=punto-footpaths.service"
assert_contains /etc/systemd/system/punto-timetable.service "OnSuccess=punto-footpaths.service"
assert_contains /etc/systemd/system/punto-history.service "transit.import_history"
assert_contains /etc/systemd/system/punto-history.timer "OnBootSec=30s"
assert_contains /etc/systemd/system/punto-osrm.service "127.0.0.1:5000:5000"
assert_contains /etc/systemd/system/punto-osrm.service "ConditionPathExists=/var/lib/punto/walking/current"
assert_contains /etc/systemd/system/punto-footpaths.service "Nice=10"
[ -d /var/lib/punto/walking ] || fail "no /var/lib/punto/walking"
assert_contains /etc/sudoers.d/punto "systemctl daemon-reload"
assert_contains /etc/sudoers.d/punto "systemctl restart punto-"
assert_contains /etc/ssh/sshd_config.d/punto.conf "PasswordAuthentication no"
assert_contains /opt/langfuse/docker-compose.override.yml "      - 3001:3000"
assert_contains /opt/langfuse/docker-compose.override.yml "127.0.0.1:5433:5432"
su postgres -c "psql -tAc \"select datcollate from pg_database where datname='"'"'punto'"'"'\"" | grep -q C.UTF-8 \
  || fail "the punto database is not C.UTF-8"

: > /tmp/cfn-signal.log
if PUNTO_FAIL_AT=6 bash /src/deploy/setup.sh > /tmp/run3.log 2>&1; then fail "a failed stage exited 0"; fi
grep -q -- "-e 1" /tmp/cfn-signal.log || fail "a failed stage did not signal failure"
grep -q "stage 6" /tmp/cfn-signal.log || fail "the failure signal does not name stage 6"
echo "setup dry run: all checks passed"
'
