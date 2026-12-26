#!/usr/bin/env bash
# Sets up the Punto machine (deploy-design §setup.sh). deploy/aws.yml runs it as root on
# first boot; it is safe to run again by hand after a fix: nothing that exists is
# overwritten (the DB password, the .env files, Langfuse's secrets).
#
# Knobs: PUNTO_DIR (default /opt/punto); PUNTO_SRC (copy the app from here instead of
# the existing checkout); PUNTO_DRY=1 (a container: no systemd, Docker or timetable
# load); CFN_STACK / CFN_RESOURCE / CFN_REGION (signal CloudFormation at the end);
# PUNTO_FAIL_AT=<stage> (tests only: fail at that stage).
set -Eeuo pipefail

PUNTO_DIR=${PUNTO_DIR:-/opt/punto}
MAP_DIR=/var/lib/punto/map
WALKING_DIR=/var/lib/punto/walking
PMTILES_VERSION=1.31.2 # the same pin as deploy/map-refresh.sh
PMTILES_SHA256=3ed7dbf4ec2e6dfe5e25b6f70d1ffc932729f93c86db353bf514dd71010a312f
LANGFUSE_DIR=${LANGFUSE_DIR:-/opt/langfuse}
LANGFUSE_TAG=v4.98.0 # Langfuse's latest release when this was written; change on purpose
APP_USER=ubuntu
DRY=${PUNTO_DRY:-0}
UV=/home/$APP_USER/.local/bin/uv
STAGE=0

signal() { # $1: 0 = done, 1 = failed; $2: the reason
  [ -n "${CFN_STACK:-}" ] || return 0
  cfn-signal -e "$1" --stack "$CFN_STACK" --resource "$CFN_RESOURCE" \
    --region "$CFN_REGION" --reason "$2" || echo "cfn-signal failed (exit $?)" >&2
}
trap 'echo "setup failed at stage $STAGE" >&2; signal 1 "setup failed at stage $STAGE"' ERR

stage() {
  STAGE=$1
  echo "== $*"
  if [ "${PUNTO_FAIL_AT:-}" = "$1" ]; then
    echo "failing on purpose (PUNTO_FAIL_AT)"
    false
  fi
}

as_app() { sudo -u "$APP_USER" -H bash -c "$1"; }

# Writes $2 to file $1 (owned by the app user, mode $3) only if it doesn't exist yet.
write_once() {
  [ -e "$1" ] && return 0
  install -o "$APP_USER" -g "$APP_USER" -m "$3" /dev/null "$1"
  printf '%s\n' "$2" > "$1"
}

stage 1 system packages
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q git curl ca-certificates build-essential openssl sudo \
  postgresql postgresql-contrib
if [ "$DRY" != 1 ] && ! command -v docker > /dev/null; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  # shellcheck disable=SC1091
  codename=$(. /etc/os-release && echo "$VERSION_CODENAME")
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc]" \
    "https://download.docker.com/linux/ubuntu $codename stable" > /etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi
id -u "$APP_USER" > /dev/null 2>&1 || useradd -m -s /bin/bash "$APP_USER"

stage 2 Node 24
if ! node --version 2> /dev/null | grep -q '^v24\.'; then
  curl -fsSL https://deb.nodesource.com/setup_24.x | bash -
  apt-get install -y -q nodejs
fi

stage 3 uv
[ -x "$UV" ] || as_app "curl -LsSf https://astral.sh/uv/install.sh | sh"

stage 4 the app and its database
if [ -n "${PUNTO_SRC:-}" ]; then # a copy of a checkout, without what each machine builds
  mkdir -p "$PUNTO_DIR"
  # Never a checkout's own secrets: this machine makes its own .env files (stage 5).
  tar -C "$PUNTO_SRC" --exclude=node_modules --exclude=.venv --exclude=.next \
    --exclude=.git --exclude=.env --exclude=.env.local -cf - . | tar -C "$PUNTO_DIR" -xf -
fi
chown -R "$APP_USER:$APP_USER" "$PUNTO_DIR"
if [ "$DRY" = 1 ]; then
  pg_ctlcluster 16 main start 2> /dev/null || true
else
  systemctl enable --now postgresql
fi
transit_env=$PUNTO_DIR/services/transit/.env
if [ -f "$transit_env" ]; then # keep the password it already has
  password=$(sed -n 's|^DATABASE_URL=postgresql://punto:\([^@]*\)@.*|\1|p' "$transit_env")
else
  password=$(openssl rand -hex 24)
fi
psql_admin() { sudo -u postgres psql -v ON_ERROR_STOP=1 -tAc "$1"; }
if [ "$(psql_admin "select 1 from pg_roles where rolname = 'punto'")" != 1 ]; then
  psql_admin "create role punto login password '$password'"
elif [ ! -f "$transit_env" ]; then # the role exists but its password was lost: reset it
  psql_admin "alter role punto password '$password'"
fi
if [ "$(psql_admin "select 1 from pg_database where datname = 'punto'")" != 1 ]; then
  psql_admin "create database punto owner punto encoding 'UTF8' lc_collate 'C.UTF-8' lc_ctype 'C.UTF-8' template template0"
fi

stage 5 the .env files
write_once "$transit_env" "DATABASE_URL=postgresql://punto:$password@127.0.0.1:5432/punto
# Fill in a contact address before launch (Nominatim's usage policy), then restart transit.
NOMINATIM_USER_AGENT=Punto/0.1" 600
write_once "$PUNTO_DIR/services/assistant/.env" "AWS_REGION=eu-north-1
# Langfuse keys (deploy/README.md): both empty = tracing off.
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
LANGFUSE_BASE_URL=http://127.0.0.1:3001" 600

stage 6 install and build
for service in transit assistant; do
  as_app "cd '$PUNTO_DIR/services/$service' && '$UV' sync --locked --no-dev --quiet"
done
as_app "cd '$PUNTO_DIR/services/transit' && '$UV' run --no-sync python -m transit.migrate"
as_app "cd '$PUNTO_DIR/services/web' && npm ci --no-audit --no-fund --loglevel=error && npm run build"

stage 7 systemd units
install -m 644 "$PUNTO_DIR"/deploy/systemd/punto-* /etc/systemd/system/
if [ "$DRY" != 1 ]; then
  systemctl daemon-reload
  systemctl enable punto-transit punto-assistant punto-web punto-timetable.timer punto-map.timer \
    punto-walking.timer punto-history.timer punto-osrm
fi

stage 8 sudo for deploys
cat > /etc/sudoers.d/punto.tmp <<EOF
# deploy.yml restarts the services and reads their logs over SSH.
$APP_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart punto-*, /usr/bin/journalctl -u punto-*, \\
  /usr/bin/install -m 644 deploy/systemd/punto-* /etc/systemd/system/, \\
  /usr/bin/systemctl daemon-reload, /usr/bin/systemctl enable --now punto-*
EOF
chmod 440 /etc/sudoers.d/punto.tmp
visudo -cqf /etc/sudoers.d/punto.tmp
mv /etc/sudoers.d/punto.tmp /etc/sudoers.d/punto

stage 9 SSH keys only
mkdir -p /etc/ssh/sshd_config.d
echo "PasswordAuthentication no" > /etc/ssh/sshd_config.d/punto.conf
[ "$DRY" = 1 ] || systemctl reload ssh || true

stage 10 Langfuse "$LANGFUSE_TAG"
if [ "$DRY" != 1 ] && [ ! -d "$LANGFUSE_DIR/.git" ]; then
  git clone --quiet --depth 1 --branch "$LANGFUSE_TAG" \
    https://github.com/langfuse/langfuse.git "$LANGFUSE_DIR"
fi
mkdir -p "$LANGFUSE_DIR"
if [ ! -f "$LANGFUSE_DIR/.env" ]; then # its secrets, once (docker-compose.yml's CHANGEME)
  pg=$(openssl rand -hex 24)
  minio=$(openssl rand -hex 24)
  install -m 600 /dev/null "$LANGFUSE_DIR/.env"
  cat > "$LANGFUSE_DIR/.env" <<EOF
POSTGRES_PASSWORD=$pg
DATABASE_URL=postgresql://postgres:$pg@postgres:5432/postgres
SALT=$(openssl rand -hex 24)
ENCRYPTION_KEY=$(openssl rand -hex 32)
NEXTAUTH_SECRET=$(openssl rand -hex 32)
CLICKHOUSE_PASSWORD=$(openssl rand -hex 24)
REDIS_AUTH=$(openssl rand -hex 24)
MINIO_ROOT_PASSWORD=$minio
LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY=$minio
LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY=$minio
LANGFUSE_S3_BATCH_EXPORT_SECRET_ACCESS_KEY=$minio
EOF
fi
# Langfuse's web on 3001, where only CloudFront may call (deploy/aws.yml); every other
# port on 127.0.0.1, and off Punto's 3000 (web) and 5432 (Postgres). NEXTAUTH_URL (the
# address people open it at) is set in /opt/langfuse/.env.
cat > "$LANGFUSE_DIR/docker-compose.override.yml" <<'EOF'
services:
  langfuse-web:
    ports: !override
      - 3001:3000
    environment:
      NEXTAUTH_URL: ${NEXTAUTH_URL:-http://localhost:3001}
      AUTH_DISABLE_SIGNUP: ${AUTH_DISABLE_SIGNUP:-false}
  minio:
    ports: !override
      - 127.0.0.1:9090:9000
      - 127.0.0.1:9091:9001
  postgres:
    ports: !override
      - 127.0.0.1:5433:5432
  langfuse-ai-gateway:
    ports: !override
      - 127.0.0.1:3031:3031
EOF
if [ "$DRY" != 1 ]; then
  systemctl enable --now docker
  (cd "$LANGFUSE_DIR" && docker compose up -d --quiet-pull)
fi

stage 11 map tools
if ! /usr/local/bin/pmtiles version 2> /dev/null | grep -q "$PMTILES_VERSION"; then
  tgz=$(mktemp)
  curl -fsSL -o "$tgz" "https://github.com/protomaps/go-pmtiles/releases/download/v$PMTILES_VERSION/go-pmtiles_${PMTILES_VERSION}_Linux_x86_64.tar.gz"
  echo "$PMTILES_SHA256  $tgz" | sha256sum -c --quiet
  tar -xzf "$tgz" -C /usr/local/bin pmtiles
  rm -f "$tgz"
fi
install -d -o "$APP_USER" -g "$APP_USER" "$MAP_DIR"

stage 12 walking engine
# OSRM's builds (walking-refresh.sh, as root; Docker is already here for Langfuse). The app
# user only reads `current` to know which build its footpaths came from.
install -d -m 755 "$WALKING_DIR"

stage 13 start the services
if [ "$DRY" != 1 ]; then
  systemctl restart punto-transit punto-assistant punto-web
  systemctl start punto-timetable.timer punto-map.timer punto-walking.timer punto-history.timer
fi

stage 14 first timetable, map and walking loads
if [ "$DRY" != 1 ]; then
  # In the background, and never fatal: if the Ministry's feed is down, the site still comes
  # up and the 05:30 timer tries again. transit picks the feed up when it lands.
  loaded=$(sudo -u postgres psql -d punto -tAc "select count(*) from gtfs.feed" 2> /dev/null || echo 0)
  if [ "${loaded:-0}" = 0 ]; then
    systemctl start --no-block punto-timetable.service || echo "timetable load not started" >&2
  fi
  # The map too (about 200 MB), in the background and never fatal: until it lands, the maps
  # show a plain background with the pins and lines on it.
  if [ ! -f "$MAP_DIR/israel.pmtiles" ]; then
    systemctl start --no-block punto-map.service || echo "map refresh not started" >&2
  fi
  # The walking engine too (a ~100 MB download and a few minutes of building), in the
  # background and never fatal: until it lands, every walk is the straight-line estimate.
  if [ ! -e "$WALKING_DIR/current" ]; then
    systemctl start --no-block punto-walking.service || echo "walking build not started" >&2
  fi
fi

stage 15 finished
signal 0 "setup complete"
echo "Punto is set up."
