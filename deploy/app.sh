#!/usr/bin/env bash
# Commands against the application on the instance, run as root over
# SSH by the just recipes of the same names:
#
#   app.sh manage COMMAND [ARGS...]   a management command in the app
#   app.sh logs [ARGS...]             the app's logs, following, from
#                                     the last 200 lines
#   app.sh env-set KEY[=VALUE]...     change settings in .env and
#                                     recreate the app with them; a KEY
#                                     without a value is asked for,
#                                     hidden and twice, and a secret
#                                     only that way
#   app.sh deployed                   the commit of the image deployed
#
# and by systemd, for the jobs in systemd/:
#
#   app.sh task NAME                  the scheduled job NAME: snapshot,
#                                     clearsessions or staging-sweep
#
# Assumptions about the host, overridable from the environment:
#
#   OTZAR_HOME     /opt/otzar. Holds compose.yml and .env; `docker
#                  compose` run there manages the application.
#   APP_SERVICE    app. The compose service running the image.
set -euo pipefail

OTZAR_HOME=${OTZAR_HOME:-/opt/otzar}
APP_SERVICE=${APP_SERVICE:-app}

# shellcheck source=SCRIPTDIR/env-file.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/env-file.sh"

die() {
    echo "app: $*" >&2
    exit 1
}

usage() {
    sed -n '5,18p' "$0" | sed 's/^# \{0,1\}//' >&2
    exit 2
}

cd "$OTZAR_HOME"
[[ -f .env ]] || die "no .env in $OTZAR_HOME"

[[ $# -ge 1 ]] || usage
action=$1
shift
case $action in
    manage)
        [[ $# -ge 1 ]] || usage
        # A terminal when there is one, for createsuperuser's prompts;
        # without one, docker compose exec needs -T.
        tty=(-T)
        if [[ -t 0 && -t 1 ]]; then
            tty=()
        fi
        exec docker compose exec "${tty[@]}" "$APP_SERVICE" \
            python manage.py "$@"
        ;;
    logs)
        exec docker compose logs --follow --tail 200 "$@" "$APP_SERVICE"
        ;;
    env-set)
        [[ $# -ge 1 ]] || usage
        refuse_secret_values app "$@" || exit 1
        # Every setting is named, valued and checked before any is
        # written, so a mistake in the third leaves the first two
        # unchanged too.
        keys=()
        values=()
        for arg in "$@"; do
            key=${arg%%=*}
            [[ $key =~ ^[A-Z][A-Z0-9_]*$ ]] || die "not a setting name: $key"
            [[ $key != OTZAR_IMAGE ]] ||
                die "deploy.sh sets OTZAR_IMAGE; deploy the commit instead"
            if [[ $arg == *=* ]]; then
                value=${arg#*=}
            else
                # Asked for rather than passed, so a secret stays out of
                # shell history and the process list.
                [[ -t 0 ]] ||
                    die "$key has no value and there is no terminal to ask for one"
                read_hidden value "$key" app ||
                    die "$key: no answer; nothing was written"
            fi
            case $value in
                *\'* | *$'\n'*)
                    die "$key: a value cannot hold a single quote or a newline"
                    ;;
            esac
            keys+=("$key")
            values+=("$value")
        done
        for i in "${!keys[@]}"; do
            set_env_value "${keys[$i]}" "${values[$i]}"
            echo "app: set ${keys[$i]}"
        done
        # up recreates the container when its environment has changed.
        docker compose up -d "$APP_SERVICE"
        ;;
    task)
        [[ $# -eq 1 ]] || usage
        # Each job's command, named here rather than in its unit, so a
        # unit needs no arguments and a job can be run by hand exactly
        # as the timer runs it.
        case $1 in
            snapshot) command=(snapshot_db) ;;
            clearsessions) command=(clearsessions) ;;
            staging-sweep) command=(cleanup_staging --apply) ;;
            *) die "no scheduled job named $1" ;;
        esac
        exec docker compose exec -T "$APP_SERVICE" \
            python manage.py "${command[@]}"
        ;;
    deployed)
        image=$(env_value OTZAR_IMAGE)
        [[ -n $image ]] || die "no image has been deployed"
        echo "${image##*:}"
        ;;
    *) usage ;;
esac
