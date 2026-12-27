# Development commands for otzar

# Recipes that serve or render a page depend on `tailwind`, so a fresh
# clone gets a styled application without anyone having to know that the
# stylesheet is generated. A build is about a second once the CLI is
# cached, so running it every time costs less than the class of bug it
# removes.

# Start the development server
dev: tailwind
    uv run python manage.py runserver

# Run tests
test *args: tailwind
    uv run pytest {{args}}

# Lint check
lint:
    uv run ruff check .

# Lint with auto-fix
lint-fix:
    uv run ruff check --fix .

# Format code
fmt:
    uv run ruff format .

# Run database migrations
migrate:
    uv run python manage.py migrate

# Create new migrations
makemigrations *args:
    uv run python manage.py makemigrations {{args}}

# Open Django shell
shell:
    uv run python manage.py shell

# Create a superuser
createsuperuser:
    uv run python manage.py createsuperuser

# Run end-to-end browser tests
test-e2e *args: tailwind
    uv run pytest tests/e2e/ {{args}}

# Full pre-push check: format, lint, process labels, unit and e2e tests
check:
    ./scripts/check.sh

# Same, without the e2e suite
check-quick:
    ./scripts/check.sh --quick

# `--force` is not optional. Without it the command rebuilds only when
# assets/input.css is newer than the output, and the classes that go
# stale are the ones a template added -- which that check never looks at.
# A full build takes about a second. DEBUG=true lets Django start
# without a .env, as in a git worktree; the stylesheet does not depend
# on it.

# Build Tailwind CSS from scratch
tailwind:
    DEBUG=true uv run python manage.py tailwind build --force

# Load test/demo data
load-test-data:
    uv run python manage.py load_test_data

# Start dev server on LAN with HTTPS (for phone barcode scanning via QR code)
lan: tailwind
    #!/usr/bin/env bash
    set -euo pipefail
    IP=$(ipconfig getifaddr en0 2>/dev/null || hostname -I 2>/dev/null | awk '{print $1}' || true)
    if [ -z "$IP" ]; then
        echo "No network address found. Is this computer on the network?" >&2
        exit 1
    fi
    CERT=tmp/cert.pem
    KEY=tmp/key.pem
    mkdir -p tmp
    # Made each time, since the address can change from one network to the next.
    mkcert -cert-file "$CERT" -key-file "$KEY" "$IP"
    # The server listens on this one address, so every address it prints is
    # one that opens, here and on a phone.
    echo "Open https://$IP:8000/ here, then scan the QR code on the barcode or title page screen with your phone."
    ALLOWED_HOSTS="$IP" CSRF_TRUSTED_ORIGINS="https://$IP:8000" \
    uv run python manage.py runserver_plus "$IP:8000" --cert-file "$CERT" --key-file "$KEY"

# Report what cleaning up old discarded scans would remove; --days N for another period
[positional-arguments]
cleanup-staging *args:
    uv run python manage.py cleanup_staging "$@"

# Delete what `cleanup-staging` reports. Not reversible.
[positional-arguments]
cleanup-staging-apply *args:
    uv run python manage.py cleanup_staging --apply "$@"

# Serve the documentation locally with live reload
docs:
    uv run mkdocs serve

# Build the documentation, failing on a broken internal link
docs-build:
    uv run mkdocs build --strict

# The instance's host scripts run over SSH as root, through
# scripts/on-host.sh. DEPLOY_HOST is the SSH destination, from the
# environment or the local .env.

# Prepare a new instance with deploy/setup.sh from the head of main
setup-host:
    scripts/setup-host.sh

# Write the instance's .env, asking for its secrets; once, before the first deploy
configure:
    scripts/on-host.sh configure.sh

# --no-snapshot, before the commit, skips the snapshot a deploy takes
# first: for a rollback, or when the app is too broken to take one.

# Deploy a commit on main to the instance; the head of main by default
[positional-arguments]
deploy *args:
    scripts/deploy-commit.sh "$@"

# Print the commit deployed on the instance, and how far main is ahead of it
deployed:
    #!/usr/bin/env bash
    set -euo pipefail
    sha=$(scripts/on-host.sh app.sh deployed)
    git fetch --quiet https://github.com/dchud/otzar.git main
    git log -1 --format='deployed: %h %s (%cr)' "$sha"
    echo "main is $(git rev-list --count "$sha..FETCH_HEAD") commits ahead of it"

# Run a management command in the app on the instance
[positional-arguments]
manage *args:
    scripts/on-host.sh app.sh manage "$@"

# Set KEY=value in the instance's .env and recreate the app; KEY alone asks for the value, and a secret only that way
[positional-arguments]
env-set *args:
    scripts/env-set.sh "$@"

# Follow the app's logs on the instance
[positional-arguments]
deploy-logs *args:
    scripts/on-host.sh app.sh logs "$@"

# Print the age of the newest backups of the instance's database
backup-status:
    scripts/on-host.sh app.sh manage backup_status

# rebuild takes exactly one of --latest, --at TIME or --snapshot DATE,
# and optionally --from PATH.

# Rebuild the production database from a backup
[positional-arguments]
rebuild *args:
    scripts/on-host.sh rebuild.sh "$@"

# Show or clear the maintenance page on the instance: on or off
[positional-arguments]
maintenance state:
    scripts/on-host.sh maintenance.sh "$@"

# Rehearse the deployment on this machine; `just rehearse` lists actions
[positional-arguments]
rehearse *args:
    scripts/rehearsal/rehearse.sh "$@"
