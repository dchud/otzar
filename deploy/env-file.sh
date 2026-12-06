# shellcheck shell=bash
# Reading and writing settings in the instance's .env, for the host
# scripts. Sourced, not run; env_value and set_env_value act on .env in
# the current directory.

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
