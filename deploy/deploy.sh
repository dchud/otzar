#!/usr/bin/env bash
# Deploy one commit's image to the instance, with the same commit's
# deploy/ directory on standard input:
#
#   git archive <sha> deploy/ |
#       ssh <host> sudo /opt/otzar/deploy.sh [--no-snapshot] <sha>
#
# In order:
#
#   1. Unpacks the directory into releases/<sha>/. When that commit's
#      deploy.sh differs from the one running, runs it instead, so each
#      commit is deployed by its own steps.
#   2. If the app is running, takes a snapshot with snapshot_db, and
#      stops if that fails. With no image deployed before, or the app
#      stopped, there is nothing to snapshot, and it says so.
#      --no-snapshot skips this step, for an app too broken to take one
#      and for a rollback. Nothing on the host has changed yet.
#   3. Installs each file that differs from the one in place, so
#      compose.yml, the Caddyfile and these scripts always come from the
#      commit being deployed, and writes caddy.env, Caddy's
#      SITE_ADDRESS, from the first name in ALLOWED_HOSTS. When either
#      changed, Caddy is reloaded, or started if it is not running; if
#      Caddy refuses the result, the previous files are put back and the
#      deploy stops with the old image still running. Then links the
#      scheduled jobs' units in systemd/ into systemd, enables their
#      timers and restarts them, so a changed schedule applies.
#   4. Pulls the image unless it is already on the host.
#   5. Sets OTZAR_IMAGE in .env to the image and starts it, so every
#      later docker compose command, and a reboot, uses the image
#      deployed last. Prints how to roll back first, so the moment to
#      return to is on screen whatever happens next. If docker compose
#      fails, OTZAR_IMAGE goes back to the previous image. The
#      entrypoint checks the replica, restores a missing database,
#      migrates it and rebuilds the search index before gunicorn
#      starts.
#   6. Follows those steps, printing each, for up to 15 minutes, and
#      stops early if the container exits. Then waits up to 60 s for
#      /health/ to answer through Caddy, removes this repository's
#      images other than the running one and the one before it, which
#      a rollback needs, and prints the age of the newest backups and
#      how to roll back.
#
# Every failure up to the health check exits non-zero; one in step 6
# says to read the app's logs before rolling back. The backup report
# and the image removal at the end only warn, since the deploy has
# succeeded by then.
#
# Rolling back is `just deploy --no-snapshot <the previous commit>`,
# then, if the deploy changed the database, `just rebuild --at <the
# printed moment>`. The image goes first: an image migrates whatever
# database it starts with, so a database restored under the newer image
# would be migrated again. Without --no-snapshot, the rollback's
# snapshot would replace the one taken before the deploy, since a day
# keeps one. A deploy with --no-snapshot prints no way back itself, so
# that the moment a rollback needs is the only one on screen.
#
# Assumptions about the host, overridable from the environment:
#
#   OTZAR_HOME     /opt/otzar. Holds compose.yml and .env; `docker
#                  compose` run there manages the application.
#   APP_SERVICE    app. The compose service running the image.
#   IMAGE_REPO     ghcr.io/dchud/otzar. The image deployed is
#                  IMAGE_REPO:<sha>.
#   CADDY_RELOAD   systemctl reload-or-restart caddy. The command that
#                  makes Caddy re-read its configuration, starting it if
#                  it is not running.
#   SYSTEMCTL      systemctl. The command, split into words, that the
#                  scheduled jobs' units are installed with.
set -euo pipefail

OTZAR_HOME=${OTZAR_HOME:-/opt/otzar}
APP_SERVICE=${APP_SERVICE:-app}
IMAGE_REPO=${IMAGE_REPO:-ghcr.io/dchud/otzar}
CADDY_RELOAD=${CADDY_RELOAD:-systemctl reload-or-restart caddy}
read -ra systemctl <<< "${SYSTEMCTL:-systemctl}"

# shellcheck source=SCRIPTDIR/env-file.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/env-file.sh"

die() {
    echo "deploy: $*" >&2
    exit 1
}

# In the environment, where the commit's own deploy.sh finds it below.
if [[ ${1:-} == --no-snapshot ]]; then
    export DEPLOY_NO_SNAPSHOT=1
    shift
fi
sha=${1:-}
# It reaches a root shell and names a directory; nothing else is valid.
[[ $# -eq 1 && $sha =~ ^[0-9a-f]{40}$ ]] ||
    die "usage: deploy.sh [--no-snapshot] <40-character commit SHA>, with the deploy/ tree on standard input"

cd "$OTZAR_HOME"
[[ -f .env ]] || die "no .env in $OTZAR_HOME"

# The site's hostname: the first name in ALLOWED_HOSTS. Caddy serves it
# and the health check asks for it.
site=$(env_value ALLOWED_HOSTS)
site=${site%%,*}
[[ -n $site ]] || die "no ALLOWED_HOSTS in .env to name the site"

# 1. Unpack the deploy/ tree.
release=releases/$sha
if [[ -n ${DEPLOY_UNPACKED:-} ]]; then
    # Run by the previous deploy.sh, which has unpacked this tree.
    [[ -f $release/deploy.sh ]] || die "$release holds no deploy/ tree"
else
    [[ ! -t 0 ]] || die "expects the deploy/ tree on standard input, from git archive"
    rm -rf "$release"
    mkdir -p "$release"
    tar -x -f - -C "$release" --strip-components=1
    [[ -f $release/deploy.sh ]] || die "standard input held no deploy/ tree"
    if ! cmp -s "$release/deploy.sh" "${BASH_SOURCE[0]}"; then
        echo "deploy: running the deploy.sh from $sha"
        DEPLOY_UNPACKED=1 exec bash "$release/deploy.sh" "$sha"
    fi
fi

# What the host writes for itself. A file of the same name in the tree
# would replace it.
for name in .env caddy.env maintenance.caddy data releases; do
    [[ ! -e $release/$name ]] ||
        die "the deploy/ tree holds $name, which is the host's own; nothing was changed"
done

# 2. The pre-deploy snapshot, before anything on the host changes.
previous=$(env_value OTZAR_IMAGE)
if [[ -z $previous ]]; then
    echo "deploy: no image deployed before; no snapshot to take"
elif [[ -n ${DEPLOY_NO_SNAPSHOT:-} ]]; then
    echo "deploy: no snapshot taken, as asked"
else
    # Assigned on its own line, so that a failing docker compose stops
    # the deploy rather than reading as "not running".
    running=$(docker compose ps --status running --quiet "$APP_SERVICE")
    if [[ -z $running ]]; then
        echo "deploy: $APP_SERVICE is not running; no snapshot to take"
    else
        docker compose exec -T "$APP_SERVICE" \
            python manage.py snapshot_db --no-ping ||
            die "the snapshot failed, so nothing was changed; to deploy without one: just deploy --no-snapshot $sha"
    fi
fi

# 3. Install the tree.
caddy_changed=0
while IFS= read -r -d '' file; do
    name=${file#"$release"/}
    if ! cmp -s "$file" "$name"; then
        if [[ $name == Caddyfile ]]; then
            caddy_changed=1
            [[ ! -f Caddyfile ]] || cp -p Caddyfile Caddyfile.previous
        fi
        mkdir -p "$(dirname "$name")"
        # Copied then renamed: bash reads a running script as it goes,
        # and this may be replacing deploy.sh itself.
        cp -p "$file" "$name.new"
        mv -f "$name.new" "$name"
        echo "deploy: installed $name"
    fi
    # git archive writes group-writable modes.
    chmod go-w "$name"
done < <(find "$release" -type f -print0)

# The Caddyfile imports this file; Caddy refuses a missing one.
[[ -f maintenance.caddy ]] || : > maintenance.caddy

if [[ $(cat caddy.env 2> /dev/null) != "SITE_ADDRESS=$site" ]]; then
    [[ ! -f caddy.env ]] || cp -p caddy.env caddy.env.previous
    echo "SITE_ADDRESS=$site" > caddy.env
    chmod 0644 caddy.env
    caddy_changed=1
    echo "deploy: wrote caddy.env: SITE_ADDRESS=$site"
fi

if [[ $caddy_changed -eq 1 ]]; then
    if eval "$CADDY_RELOAD"; then
        rm -f Caddyfile.previous caddy.env.previous
        echo "deploy: Caddy reloaded"
    else
        [[ ! -f Caddyfile.previous ]] || mv -f Caddyfile.previous Caddyfile
        [[ ! -f caddy.env.previous ]] || mv -f caddy.env.previous caddy.env
        die "Caddy refused the new configuration; the previous Caddyfile and caddy.env are back in place and ${previous:-no image} is still running"
    fi
fi

# The scheduled jobs. The units are linked from systemd/ rather than
# copied, so systemd reads the files just installed; daemon-reload
# picks up a changed unit, and restarting a timer applies a changed
# schedule without running its job. Every step is safe to repeat, so
# it runs on every deploy rather than tracking what changed.
timers=()
for unit in systemd/*.timer; do
    timers+=("${unit#systemd/}")
done
if ! {
    "${systemctl[@]}" link "$PWD/systemd/otzar-task@.service" &&
        "${systemctl[@]}" enable "${timers[@]/#/$PWD/systemd/}" &&
        "${systemctl[@]}" daemon-reload &&
        "${systemctl[@]}" restart "${timers[@]}"
}; then
    die "systemd refused the scheduled jobs' units; ${previous:-no image} is still running"
fi
echo "deploy: scheduled jobs installed: ${timers[*]}"

# 4. The image.
image=$IMAGE_REPO:$sha
if ! docker image inspect "$image" > /dev/null 2>&1; then
    docker pull "$image" ||
        die "cannot pull $image; ${previous:-no image} is still running"
fi

# 5. Start it. The moment before the switch is the state to roll back
# to.
rollback_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)
how_to_roll_back() {
    [[ -n $previous && $previous != "$image" ]] || return 0
    [[ -z ${DEPLOY_NO_SNAPSHOT:-} ]] || return 0
    echo "deploy: to roll back: just deploy --no-snapshot ${previous##*:}"
    echo "deploy: then, only if this deploy changed the database: just rebuild --at $rollback_at (discards everything entered since)"
}
how_to_roll_back
set_env_value OTZAR_IMAGE "$image"
echo "deploy: starting $image (previously ${previous:-none})"
if ! docker compose up -d; then
    set_env_value OTZAR_IMAGE "$previous"
    die "docker compose up failed; OTZAR_IMAGE is back to ${previous:-empty}"
fi

# 6. Follow the start, then check it. The entrypoint writes the step it
# is on to /run/otzar-start in the container. Migrating and rebuilding
# the search index take longer as the catalog grows, so the start has
# its own, longer limit, and the health check's covers only gunicorn
# starting and Caddy's first certificate.
#
# A start that fails exits the container, and Docker restarts it, so a
# restart ends the wait at once. A container that compose left running,
# because nothing about it changed, reports the step it reached and is
# followed the same way. An image whose entrypoint writes no step, as a
# rollback to an older one may be, is followed by /health/ alone.
start_limit=900
health_limit=60

start_failed() {
    echo "deploy: $1; $image is in place" >&2
    echo "deploy: read the app's logs before rolling back: just deploy-logs" >&2
    how_to_roll_back >&2
    exit 1
}

container=$(docker compose ps --all --quiet "$APP_SERVICE")
restarts() {
    docker inspect --format '{{.RestartCount}}' "$container" 2> /dev/null
}
started_with=$(restarts)
check_running() {
    [[ $(restarts) == "$started_with" ]] ||
        start_failed "the app exited during its start and was restarted"
}

# Straight to Caddy on this host, whatever DNS and the firewall say,
# with the site's name for the certificate and the Host header.
healthy() {
    curl -fs -o /dev/null --max-time 5 \
        --resolve "$site:443:127.0.0.1" "https://$site/health/"
}

waited_from=$SECONDS
deadline=$((SECONDS + start_limit))
shown=
shown_at=$SECONDS
while :; do
    check_running
    step=$(docker compose exec -T "$APP_SERVICE" \
        cat /run/otzar-start 2> /dev/null) || step=
    [[ $step == "starting gunicorn" ]] && break
    [[ -z $step ]] && healthy && break
    if [[ -n $step && $step != "$shown" ]]; then
        echo "deploy: app: $step"
        shown=$step
        shown_at=$SECONDS
    elif ((SECONDS - shown_at >= 30)); then
        echo "deploy: app: still ${shown:-starting}, $((SECONDS - waited_from)) s in"
        shown_at=$SECONDS
    fi
    if ((SECONDS >= deadline)); then
        start_failed "the app's start did not finish within $((start_limit / 60)) min (last step: ${shown:-none})"
    fi
    sleep 2
done
echo "deploy: app: ${step:-answering}"

deadline=$((SECONDS + health_limit))
until healthy; do
    check_running
    if ((SECONDS >= deadline)); then
        start_failed "https://$site/health/ did not answer within $health_limit s of gunicorn starting"
    fi
    sleep 2
done
echo "deploy: https://$site/health/ answers"

# Nothing else removes old images, and each deploy leaves one behind.
if listed=$(docker image ls "$IMAGE_REPO" --format '{{.Repository}}:{{.Tag}}'); then
    for old in $listed; do
        case $old in
            "$image" | "$previous" | *:"<none>") continue ;;
        esac
        docker image rm "$old" > /dev/null &&
            echo "deploy: removed $old" ||
            echo "deploy: could not remove $old" >&2
    done
else
    echo "deploy: could not list the images of $IMAGE_REPO" >&2
fi

docker compose exec -T "$APP_SERVICE" python manage.py backup_status ||
    echo "deploy: backup_status failed; the deploy itself succeeded" >&2
how_to_roll_back
echo "deploy: done, $image"
