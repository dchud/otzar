#!/usr/bin/env bash
# Change settings in the instance's .env, through app.sh env-set on the
# instance:
#
#   scripts/env-set.sh KEY[=VALUE]...
#
# A secret given as KEY=VALUE is refused here, before it is sent: on the
# command line over SSH it would be in the process lists and in the
# instance's log of what sudo ran. Named alone, it is asked for on the
# instance without being shown.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=SCRIPTDIR/../deploy/env-file.sh
source "$here/../deploy/env-file.sh"

refuse_secret_values env-set "$@" || exit 1
exec "$here/on-host.sh" app.sh env-set "$@"
