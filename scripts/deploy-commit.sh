#!/usr/bin/env bash
# The operator's half of a deploy, run by `just deploy [--no-snapshot]
# [COMMIT]`: check the commit, then send its deploy/ directory to the
# instance and run deploy/deploy.sh there, as root, over SSH.
# --no-snapshot passes to it: deploy without a snapshot first.
#
# COMMIT defaults to the head of main on GitHub, after a fetch; any name
# git resolves will do. It is refused unless:
#
#   - it is on main on GitHub, so a branch that has not been merged
#     cannot reach the instance;
#   - ghcr.io/dchud/otzar:<sha> can be pulled without logging in, as the
#     instance pulls it. CI publishes that image only after every
#     required check has passed on the commit.
#
# What is deployed is the commit's image, never this working tree, so
# uncommitted changes here cannot reach the instance. DEPLOY_HOST is the
# SSH destination, from the environment or the local .env.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
image_repo=dchud/otzar

die() {
    echo "deploy: $*" >&2
    exit 1
}

options=
if [[ ${1:-} == --no-snapshot ]]; then
    options=--no-snapshot
    shift
fi
[[ $# -le 1 && ${1:-} != -* ]] ||
    die "usage: just deploy [--no-snapshot] [COMMIT]"

# Fetched by URL, so the check does not depend on what this checkout
# calls its remotes, or on whether one of them is a fork.
git fetch --quiet https://github.com/dchud/otzar.git main
main=$(git rev-parse FETCH_HEAD)

name=${1:-$main}
sha=$(git rev-parse --verify --quiet "$name^{commit}") ||
    die "not a commit: $name"
git merge-base --is-ancestor "$sha" "$main" ||
    die "${sha:0:12} is not on main on GitHub; only merged commits are deployed"

# An anonymous pull, as the instance makes it: a token for the
# repository, then the tag's manifest.
token=$(curl -fsS "https://ghcr.io/token?scope=repository:$image_repo:pull" |
    sed -n 's/.*"token":"\([^"]*\)".*/\1/p') ||
    die "ghcr.io gave no anonymous pull token for $image_repo; is the package public?"
status=$(curl -s -o /dev/null -w '%{http_code}' --head \
    -H "Authorization: Bearer $token" \
    -H "Accept: application/vnd.oci.image.index.v1+json" \
    -H "Accept: application/vnd.oci.image.manifest.v1+json" \
    -H "Accept: application/vnd.docker.distribution.manifest.v2+json" \
    "https://ghcr.io/v2/$image_repo/manifests/$sha")
case $status in
    200) ;;
    404) die "no image ghcr.io/$image_repo:$sha; CI publishes one after every check passes on the commit, so check its run" ;;
    401 | 403) die "ghcr.io refused an anonymous pull of $image_repo; set the package public" ;;
    *) die "ghcr.io answered $status for $image_repo:$sha" ;;
esac

echo "deploy: $(git log -1 --format='%h %s' "$sha")"
git archive --format=tar "$sha" deploy/ |
    scripts/on-host.sh deploy.sh ${options:+"$options"} "$sha"
