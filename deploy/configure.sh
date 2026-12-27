#!/usr/bin/env bash
# Write the application's .env, once, before the first deploy:
#
#   configure.sh               on the instance, as `just configure` runs
#                              it: writes /opt/otzar/.env for the site
#   configure.sh --local DIR   writes DIR/.env for the local rehearsal
#                              (scripts/rehearsal/)
#
# An existing .env is left alone. The instance's is changed a setting at
# a time with `just env-set`; the rehearsal's is replaced by `just
# rehearse clean`.
#
# The values come from four places:
#
#   generated   SECRET_KEY
#   fixed here  DEBUG, DATA_DIR, CLAUDE_MODEL, OCR_EFFORT,
#               OCR_DAILY_CALL_CAP, RECORD_ID_PREFIX, FORWARDED_ALLOW_IPS,
#               STAGING_RETENTION_DAYS and LITESTREAM_REPLICA_PATH: the
#               app's own settings, the same for every deployment
#   asked for   on the instance: everything particular to the deployment,
#               none of which this repository holds. Shown as typed: the
#               hostname (ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS),
#               AWS_S3_REGION, the two buckets and TIME_ZONE, UTC when
#               left empty. Then, with the answers hidden and each asked
#               for twice: SITE_PASSWORD, generated when left empty, and
#               ANTHROPIC_API_KEY, BACKUP_PING_URL and
#               STAGING_SWEEP_PING_URL, left empty when not given.
#   rehearsal   with --local, values for this machine in place of the
#               answers: otzar.localhost, moto's buckets, endpoint and
#               stand-in access key, UTC, a generated site password, and
#               no Anthropic key, so OCR is not available there.
#
# The instance's .env holds no AWS access key: boto3 and Litestream use
# the instance role. OTZAR_HOME (default /opt/otzar) is where the
# instance's .env goes.
set -euo pipefail

# shellcheck source=SCRIPTDIR/env-file.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/env-file.sh"

die() {
    echo "configure: $*" >&2
    exit 1
}

usage() {
    sed -n '3,7p' "$0" | sed 's/^# \{0,1\}//' >&2
    exit 2
}

# Ask for a value, shown as typed. An empty answer becomes DEFAULT when
# one is given; any other answer must match PATTERN, which describes
# WHAT.
ask_shown() {
    local name=$1 prompt=$2 pattern=$3 what=$4 default=${5-} answer
    read -rp "$prompt: " answer || {
        echo
        die "no answer; nothing was written"
    }
    if [[ -z $answer && -n $default ]]; then
        answer=$default
    elif [[ ! $answer =~ $pattern ]]; then
        die "not $what: '$answer'; nothing was written"
    fi
    printf -v "$name" '%s' "$answer"
}

# Ask for a value without showing it, twice, as read_hidden does,
# refusing one .env cannot hold.
ask() {
    local name=$1 prompt=$2 answer
    read_hidden answer "$prompt" configure ||
        die "no answer; nothing was written"
    case $answer in
        *\'*) die "a value cannot hold a single quote" ;;
    esac
    printf -v "$name" '%s' "$answer"
}

case $# in
    0)
        local_mode=0
        dir=${OTZAR_HOME:-/opt/otzar}
        ;;
    2)
        [[ $1 == --local ]] || usage
        local_mode=1
        dir=$2
        ;;
    *) usage ;;
esac

if [[ -e $dir/.env ]]; then
    if [[ $local_mode -eq 1 ]]; then
        echo "configure: $dir/.env exists; leaving it alone" >&2
        exit 0
    fi
    die "$dir/.env exists; change a setting with: just env-set KEY"
fi

secret_key=$(openssl rand -hex 32)
if [[ $local_mode -eq 1 ]]; then
    site=otzar.localhost
    region=us-east-1
    time_zone=UTC
    media_bucket=otzar-media
    backup_bucket=otzar-backup
    endpoint_url=http://s3.otzar.localhost:9000
    access_key_id=rehearsal
    secret_access_key=rehearsal
    site_password=
    anthropic_api_key=
    backup_ping_url=
    staging_sweep_ping_url=
else
    endpoint_url=
    access_key_id=
    secret_access_key=
    [[ -t 0 ]] ||
        die "asks for the deployment's values and there is no terminal; run it with: just configure"
    echo "configure: writing $dir/.env; these are shown as they are typed"
    # Every answer comes before anything is written, so stopping here
    # leaves no .env behind.
    ask_shown site "The site's hostname, as visitors type it" \
        '^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]([a-z0-9-]*[a-z0-9])?$' \
        "a lowercase hostname"
    ask_shown region "AWS_S3_REGION, the buckets' region" \
        '^[a-z]{2}(-[a-z]+)+-[0-9]+$' "an AWS region"
    bucket='^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$'
    ask_shown media_bucket "AWS_S3_MEDIA_BUCKET, the images' bucket" \
        "$bucket" "an S3 bucket name"
    ask_shown backup_bucket "AWS_S3_BACKUP_BUCKET, the backups' bucket" \
        "$bucket" "an S3 bucket name"
    [[ $backup_bucket != "$media_bucket" ]] ||
        die "the backups need a bucket of their own; nothing was written"
    ask_shown time_zone \
        "TIME_ZONE, where the site's day begins and ends (empty for UTC)" \
        '^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+)*$' \
        "a time zone name" UTC
    [[ -f /usr/share/zoneinfo/$time_zone ]] ||
        die "no time zone named '$time_zone'; nothing was written"
    echo "configure: the rest are not shown as they are typed"
    ask site_password \
        "SITE_PASSWORD, asked of visitors before the login page (empty to generate one)"
    ask anthropic_api_key "ANTHROPIC_API_KEY (empty for none: no OCR)"
    ask backup_ping_url "BACKUP_PING_URL (empty for none)"
    ask staging_sweep_ping_url "STAGING_SWEEP_PING_URL (empty for none)"
    [[ -n $backup_ping_url ]] ||
        echo "configure: BACKUP_PING_URL is empty, so a failed backup is recorded only on the instance; see Check-ins in docs/deployment.md" >&2
    [[ -n $staging_sweep_ping_url ]] ||
        echo "configure: STAGING_SWEEP_PING_URL is empty, so a failed staging sweep is recorded only on the instance" >&2
fi
generated_password=
if [[ -z $site_password ]]; then
    site_password=$(openssl rand -hex 8)
    generated_password=$site_password
fi

mkdir -p "$dir"
trap 'rm -f "$dir/.env.new"' EXIT
(
    umask 077
    {
        echo "# Written by configure.sh. Holds secrets: mode 0600."
        env_line SECRET_KEY "$secret_key"
        echo "DEBUG=false"
        env_line ALLOWED_HOSTS "$site"
        env_line CSRF_TRUSTED_ORIGINS "https://$site"
        echo "# Inside the container; compose.yml mounts ./data here."
        echo "DATA_DIR=/data"
        env_line TIME_ZONE "$time_zone"
        echo "CLAUDE_MODEL=claude-sonnet-5-6"
        echo "OCR_EFFORT=medium"
        echo "OCR_DAILY_CALL_CAP=500"
        echo "RECORD_ID_PREFIX=otzar-"
        echo "# The gateway of the fixed subnet in compose.yml, which is where"
        echo "# Caddy's requests arrive from."
        echo "FORWARDED_ALLOW_IPS=172.30.0.1"
        env_line SITE_PASSWORD "$site_password"
        env_line ANTHROPIC_API_KEY "$anthropic_api_key"
        env_line BACKUP_PING_URL "$backup_ping_url"
        echo "STAGING_RETENTION_DAYS=30"
        env_line STAGING_SWEEP_PING_URL "$staging_sweep_ping_url"
        env_line AWS_S3_MEDIA_BUCKET "$media_bucket"
        env_line AWS_S3_BACKUP_BUCKET "$backup_bucket"
        env_line AWS_S3_REGION "$region"
        echo "LITESTREAM_REPLICA_PATH=litestream/db"
        if [[ -n $access_key_id ]]; then
            env_line AWS_ACCESS_KEY_ID "$access_key_id"
            env_line AWS_SECRET_ACCESS_KEY "$secret_access_key"
        else
            echo "# No AWS access key: boto3 and Litestream use the instance role."
        fi
        if [[ -n $endpoint_url ]]; then
            env_line AWS_S3_ENDPOINT_URL "$endpoint_url"
        fi
    } > "$dir/.env.new"
)
mv "$dir/.env.new" "$dir/.env"
echo "configure: wrote $dir/.env for https://$site"
if [[ -n $generated_password ]]; then
    echo "configure: site password: $generated_password"
fi
if [[ $local_mode -eq 0 && -z $anthropic_api_key ]]; then
    echo "configure: no ANTHROPIC_API_KEY, so no OCR until: just env-set ANTHROPIC_API_KEY"
fi
