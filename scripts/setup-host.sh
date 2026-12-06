#!/usr/bin/env bash
# Prepare a new instance: unpack the deploy/ tree from the head of main
# on GitHub into /opt/otzar and run its setup.sh there, as root over
# SSH. Run again, it changes nothing already in place.
#
#   scripts/setup-host.sh
#
# DEPLOY_HOST is the SSH destination, from the environment or the local
# .env, as for scripts/on-host.sh.
set -euo pipefail

die() {
    echo "setup-host: $*" >&2
    exit 1
}

[[ $# -eq 0 ]] || die "usage: scripts/setup-host.sh"
host=${DEPLOY_HOST:-$(sed -n 's/^DEPLOY_HOST=//p' .env 2>/dev/null | tail -n 1)}
[[ -n $host ]] || die "set DEPLOY_HOST in .env or the environment"

# By URL, so no particular remote name is assumed.
git fetch --quiet https://github.com/dchud/otzar.git main
sha=$(git rev-parse FETCH_HEAD)
echo "setup-host: $(git log -1 --format='%h %s' "$sha")"
git archive --format=tar "$sha" deploy/ |
    ssh "$host" 'sudo install -m 0755 -d /opt/otzar &&
        sudo tar -x -f - -C /opt/otzar --strip-components=1 --no-same-owner &&
        sudo /opt/otzar/setup.sh'
