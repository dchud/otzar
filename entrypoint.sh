#!/bin/sh
# Container entrypoint.
#
#   /entrypoint.sh          restore if needed, then serve under Litestream
#   /entrypoint.sh serve    migrate, rebuild the search index and run
#                           gunicorn (what Litestream runs)
#
# With a backup bucket configured, the database is replicated to
# s3://$AWS_S3_BACKUP_BUCKET/$LITESTREAM_REPLICA_PATH. LITESTREAM_MODE
# chooses how much of that happens: replicate (the default) restores a
# missing database and replicates; restore-only restores a missing
# database and serves without replicating, so a restore drill cannot
# write into production's replica; off, or an empty
# AWS_S3_BACKUP_BUCKET, does neither and serves directly.
#
# Before restoring, manage.py check_replica refuses a start that would
# serve or replicate the wrong data: a replica path a rebuild has moved
# on from, an empty start against a bucket that holds a replica, or a
# database behind its replica. The container then exits, and /health/
# stops answering.
#
# Each step of the start is logged and written to $START_STEP, in the
# container's own filesystem, which a new container starts without.
# deploy.sh reads it to follow a start: migrating and rebuilding the
# index take longer as the catalog grows, and /health/ answers only
# once gunicorn runs.
#
# DEBUG set to true is refused, here and before every start: the image is
# what the site runs, and with DEBUG on, Django shows a stranger the
# settings and source of any page that fails, and turns off the
# production settings (HTTPS-only cookies, HSTS). ALLOW_DEBUG=true lets
# it through, for a container run on purpose to see a fault.
set -eu

is_true() {
    case "$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')" in
        true | 1 | yes) return 0 ;;
        *) return 1 ;;
    esac
}

# The settings read DEBUG the same way: true, 1 or yes, in any case.
if is_true "${DEBUG:-}" && ! is_true "${ALLOW_DEBUG:-}"; then
    echo "entrypoint: DEBUG is true; the image does not serve with it on. Set DEBUG=false, or ALLOW_DEBUG=true to run it on purpose" >&2
    exit 1
fi

# deploy.sh reads the step from this file; another can be named for a
# run outside the image, where /run may not be writable.
START_STEP=${START_STEP:-/run/otzar-start}

step() {
    printf '%s\n' "$1" > "$START_STEP"
    echo "entrypoint: $1" >&2
}

serve() {
    step "migrating the database"
    python manage.py migrate --noinput

    # The index holds text as the code that built it read it, so each
    # start builds it again, before the first search rather than in it.
    # The rebuild is one transaction: if it fails, the index is as it
    # was, and the catalog is served with that.
    step "rebuilding the search index"
    python manage.py reindex ||
        echo "entrypoint: the search index was not rebuilt; run manage.py reindex" >&2

    # Threads rather than sync workers: OCR and the SRU cascade both run
    # inside the request and can each hold it for tens of seconds, and
    # with two sync workers two such requests would stall every other
    # page.
    #
    # --forwarded-allow-ips names the proxy whose X-Forwarded-* headers
    # gunicorn passes through to Django. gunicorn's default, 127.0.0.1,
    # is the proxy only when both share a network namespace; with the
    # proxy on the host and gunicorn in a container, requests arrive
    # from the Docker bridge, so the deployment sets FORWARDED_ALLOW_IPS
    # to that address.
    #
    # The access log's first field is X-Forwarded-For, which Caddy sets
    # to the client's address; the connection itself always comes from
    # the proxy. A request that bypasses Caddy logs "-".
    #
    # exec, so that gunicorn is the process the stop signal reaches:
    # Litestream's child under replication, the container's first
    # process otherwise. On SIGTERM it stops taking requests and gives
    # those under way --graceful-timeout seconds to finish.
    # stop_grace_period in deploy/compose.yml allows for that and for
    # Litestream's last sync before Docker kills the container.
    step "starting gunicorn"
    exec gunicorn otzar.wsgi:application \
        --bind 0.0.0.0:8000 \
        --worker-class gthread \
        --workers 2 \
        --threads 4 \
        --timeout 120 \
        --graceful-timeout 30 \
        --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
        --access-logfile - \
        --access-logformat '%({x-forwarded-for}i)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s "%(f)s" "%(a)s"' \
        --error-logfile -
}

if [ "${1:-}" = serve ]; then
    serve
fi

step "starting"

# Without DATA_DIR the settings fall back to the project directory, and
# /app is the image's own filesystem: the catalog would be written into
# the container and discarded by the next deploy. Anything under /app is
# refused for the same reason.
if [ -z "${DATA_DIR:-}" ]; then
    echo "entrypoint: DATA_DIR is not set; point it at the mounted data directory" >&2
    exit 1
fi
DATA_DIR=$(realpath -m "$DATA_DIR")
export DATA_DIR
case "$DATA_DIR" in
    /app | /app/*)
        echo "entrypoint: DATA_DIR is $DATA_DIR, inside the image; point it at the mounted data directory" >&2
        exit 1
        ;;
esac
mkdir -p "$DATA_DIR"

mode=$(printf '%s' "${LITESTREAM_MODE:-replicate}" | tr '[:upper:]' '[:lower:]')
case "$mode" in
    replicate | restore-only | off) ;;
    *)
        echo "entrypoint: LITESTREAM_MODE is '$mode'; expected replicate, restore-only or off" >&2
        exit 1
        ;;
esac

if [ "$mode" = off ] || [ -z "${AWS_S3_BACKUP_BUCKET:-}" ]; then
    echo "entrypoint: Litestream is off (LITESTREAM_MODE=off or no AWS_S3_BACKUP_BUCKET); the database is neither restored nor replicated" >&2
    serve
fi

litestream-config > /etc/litestream.yml
step "checking the replica"
python manage.py check_replica

# A fresh disk pulls the latest replicated copy before migrate runs. An
# existing database is left alone, and an empty replica (the first
# start) restores nothing and lets migrate create the database.
step "restoring the database if it is missing"
litestream restore -config /etc/litestream.yml \
    -if-db-not-exists -if-replica-exists \
    -o "$DATA_DIR/db.sqlite3" "$DATA_DIR/db.sqlite3"

if [ "$mode" = restore-only ]; then
    echo "entrypoint: LITESTREAM_MODE=restore-only; the database is not replicated" >&2
    serve
fi

# Replication runs while migrations write, and Litestream exits when
# gunicorn does. It forwards the container's stop signal to gunicorn and
# syncs the last changes before exiting.
exec litestream replicate -config /etc/litestream.yml \
    -exec "/entrypoint.sh serve"
