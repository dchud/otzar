# shellcheck shell=bash
# Reading and writing settings in the instance's .env, and asking for
# one, for the host scripts. Sourced, not run; env_value and
# set_env_value act on .env in the current directory.

# The last assignment of KEY in .env, without surrounding quotes.
env_value() {
    sed -n "s/^$1=//p" .env | tail -n 1 | sed "s/^[\"']//; s/[\"']\$//"
}

# KEY=VALUE as .env holds it. A value holding anything but letters,
# digits and . _ - / : @ + is written in single quotes, which docker
# compose reads literally, $ included; a value holding a single quote or
# a newline is refused.
env_line() {
    local key=$1 value=$2 plain='^[A-Za-z0-9._/:@+-]*$'
    case $value in
        *\'* | *$'\n'*)
            echo "env-file: $key: a value cannot hold a single quote or a newline" >&2
            return 1
            ;;
    esac
    [[ $value =~ $plain ]] || value="'$value'"
    printf '%s=%s\n' "$key" "$value"
}

# Replace KEY's line in .env, or append one, as env_line writes it. The
# file is rewritten with mode 0600, since it holds the instance's
# secrets.
set_env_value() {
    local line
    line=$(env_line "$1" "$2") || return 1
    (
        umask 077
        # Through the environment: awk -v would read backslash escapes.
        ENV_FILE_LINE=$line awk -v key="$1" '
            index($0, key "=") == 1 {
                if (!done) print ENVIRON["ENV_FILE_LINE"]
                done = 1
                next
            }
            { print }
            END { if (!done) print ENVIRON["ENV_FILE_LINE"] }
        ' .env > .env.update
    )
    mv .env.update .env
}

# The settings that are secrets. configure.sh asks for these without
# showing them, and env-set takes one only by asking: given as
# KEY=VALUE, the value would be in shell history, in the process lists
# and in sudo's log of the command it ran.
SECRET_SETTINGS=(
    SECRET_KEY
    SITE_PASSWORD
    ANTHROPIC_API_KEY
    BACKUP_PING_URL
    STAGING_SWEEP_PING_URL
)

# Refuse a secret among ARGS given as KEY=VALUE, saying which, with WHO
# naming the script. Returns 1 for the first one found.
refuse_secret_values() {
    local who=$1 arg key secret
    shift
    for arg in "$@"; do
        [[ $arg == *=* ]] || continue
        key=${arg%%=*}
        for secret in "${SECRET_SETTINGS[@]}"; do
            if [[ $key == "$secret" ]]; then
                echo "$who: $key is a secret; name it alone, as just env-set $key, and type it when asked" >&2
                return 1
            fi
        done
    done
}

# Ask for a value without showing it, into the variable NAME. It is asked
# for twice, and again until the two answers match, since a mistyped
# value that is not shown would otherwise be stored unseen. WHO names the
# script in the message. Returns 1 when there is no answer to read.
read_hidden() {
    local name=$1 prompt=$2 who=$3 first second
    while :; do
        read -rsp "$prompt: " first || {
            echo
            return 1
        }
        echo
        read -rsp "Again, to check: " second || {
            echo
            return 1
        }
        echo
        if [[ $first == "$second" ]]; then
            break
        fi
        echo "$who: the two did not match; type it again" >&2
    done
    printf -v "$name" '%s' "$first"
}
