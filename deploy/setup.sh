#!/usr/bin/env bash
# Prepare a new Ubuntu 24.04 instance to run the application, before
# `just configure` and the first deploy. `just setup-host` unpacks the
# head of main's deploy/ tree into /opt/otzar and runs this from there
# as root. Run again, it changes nothing that is already in place.
#
#   1. Installs every pending update.
#   2. Installs Docker Engine and the Compose plugin from Docker's apt
#      repository.
#   3. Installs Caddy from Caddy's apt repository at CADDY_VERSION, the
#      version the rehearsal runs, and holds it there: Ubuntu's own
#      package is 2.6, and maintenance-on.caddy needs 2.7 or later.
#      /etc/caddy/Caddyfile imports /opt/otzar/Caddyfile, and a systemd
#      drop-in gives Caddy /opt/otzar/caddy.env and nothing else of the
#      host's, so it reads the site's name without seeing .env. Until
#      the first deploy writes caddy.env, Caddy is left stopped; the
#      deploy starts it.
#   4. Adds a 1 GiB swap file. The instance has 1 GiB of memory, and
#      snapshot_db's test restore runs a second Litestream beside the
#      app.
#   5. Has unattended-upgrades install Docker's updates as well as
#      Ubuntu's, and restart the instance at REBOOT_TIME (UTC) when an
#      update needs it. The scheduled jobs in systemd/ run before then.
#   6. Creates /opt/otzar/data, the database's directory, which the
#      container mounts as DATA_DIR.
#
# Last, it says whether the instance needs restarting.
set -euo pipefail

CADDY_VERSION=2.11.4
REBOOT_TIME=08:30
OTZAR_HOME=/opt/otzar

export DEBIAN_FRONTEND=noninteractive

die() {
    echo "setup: $*" >&2
    exit 1
}

say() {
    echo "setup: $*"
}

[[ $EUID -eq 0 ]] || die "run as root"
# shellcheck source=/dev/null
source /etc/os-release
[[ $ID == ubuntu ]] || die "expects Ubuntu; this is $PRETTY_NAME"

# 1. Updates.
say "installing updates"
apt-get update -q
apt-get upgrade -y -q
apt-get install -y -q ca-certificates curl unattended-upgrades

# 2 and 3. The two repositories, written every time so a rerun repairs
# an edited file.
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
    -o /etc/apt/keyrings/docker.asc
curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
    -o /etc/apt/keyrings/caddy.asc
chmod a+r /etc/apt/keyrings/docker.asc /etc/apt/keyrings/caddy.asc
cat > /etc/apt/sources.list.d/docker.sources <<SOURCES
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
SOURCES
cat > /etc/apt/sources.list.d/caddy.sources <<'SOURCES'
Types: deb
URIs: https://dl.cloudsmith.io/public/caddy/stable/deb/debian
Suites: any-version
Components: main
Signed-By: /etc/apt/keyrings/caddy.asc
SOURCES
apt-get update -q

say "installing Docker"
apt-get install -y -q docker-ce docker-ce-cli containerd.io \
    docker-compose-plugin
systemctl enable --now docker

say "installing Caddy $CADDY_VERSION"
# The package's own /etc/caddy/Caddyfile is replaced below; confold
# keeps that replacement when a later version is installed.
apt-get install -y -q --allow-change-held-packages \
    -o Dpkg::Options::=--force-confold "caddy=$CADDY_VERSION"
apt-mark hold caddy > /dev/null
cat > /etc/caddy/Caddyfile <<CADDYFILE
# Written by $OTZAR_HOME/setup.sh. The site is in $OTZAR_HOME/Caddyfile,
# which each deploy installs.
import $OTZAR_HOME/Caddyfile
CADDYFILE
install -m 0755 -d /etc/systemd/system/caddy.service.d
cat > /etc/systemd/system/caddy.service.d/otzar.conf <<DROPIN
# Written by $OTZAR_HOME/setup.sh. SITE_ADDRESS, the site's hostname,
# which deploy.sh writes from ALLOWED_HOSTS in .env. Nothing else of
# the host's environment reaches Caddy.
[Service]
EnvironmentFile=$OTZAR_HOME/caddy.env
DROPIN
systemctl daemon-reload
systemctl enable caddy
if [[ ! -f $OTZAR_HOME/caddy.env ]]; then
    # The package started Caddy on its own default site.
    systemctl stop caddy
fi

# 4. Swap.
if ! grep -qx /swapfile <<< "$(swapon --show=NAME --noheadings)"; then
    if [[ ! -f /swapfile ]]; then
        fallocate -l 1G /swapfile
        chmod 0600 /swapfile
        mkswap /swapfile > /dev/null
    fi
    swapon /swapfile
    say "swap: 1 GiB in /swapfile"
fi
grep -q '^/swapfile ' /etc/fstab ||
    echo '/swapfile none swap sw 0 0' >> /etc/fstab

# 5. Automatic updates. The quotes around the heredoc's word keep
# ${distro_codename} for unattended-upgrades to fill in.
cat > /etc/apt/apt.conf.d/52otzar-upgrades <<'UPGRADES'
// Written by /opt/otzar/setup.sh. Ubuntu's security updates, and
// Docker's, installed daily, with a restart when one needs it.
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
Unattended-Upgrade::Origins-Pattern {
    "origin=Docker,archive=${distro_codename},label=Docker CE";
};
Unattended-Upgrade::Automatic-Reboot "true";
UPGRADES
echo "Unattended-Upgrade::Automatic-Reboot-Time \"$REBOOT_TIME\";" \
    >> /etc/apt/apt.conf.d/52otzar-upgrades

# 6. The application's directory. git archive writes group-writable
# modes.
install -m 0700 -d "$OTZAR_HOME/data"
chmod -R go-w "$OTZAR_HOME"

say "Docker $(docker version --format '{{.Server.Version}}'), $(docker compose version --short) Compose, Caddy $(caddy version | cut -d' ' -f1)"
if [[ -f /var/run/reboot-required ]]; then
    say "an update needs a restart: sudo reboot, then go on"
fi
say "done"
