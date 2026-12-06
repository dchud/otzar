# Deployment

The deployed site is one container on one instance, behind Caddy, which
terminates TLS. The application's image is built by CI and pulled by the
instance; the instance builds nothing and holds no credential for GitHub.
Every command on this page runs from the owner's machine, in a checkout of
this repository, and reaches the instance over SSH.

## Publishing an image

Every commit on `main` is built into an image by the `publish-image` job in
`.github/workflows/ci.yml`, after `lint`, `test` and `test-e2e` have passed on
that commit. A pull request publishes nothing. Merging publishes; deploying is
a separate step.

The image is `ghcr.io/dchud/otzar:<full commit SHA>`, also tagged `main`. It
is built for `linux/arm64`, the instance's architecture, on a GitHub ARM
runner. The commit is built into the image as `GIT_COMMIT`, and the site's
footer shows it.

The package is public, so the instance pulls without logging in. GHCR creates
a package private on its first push: before the first deploy, set it public
once, under **Package settings** on the package's GitHub page.

## Deploying

```bash
just deploy            # the head of main on GitHub
just deploy 1a2b3c4    # a given commit on main
```

`DEPLOY_HOST`, in the local `.env` or the environment, names the instance's
SSH destination. `just deploy` fetches `main` from GitHub and refuses a commit
that is not on it, or whose image cannot be pulled anonymously from GHCR. It
then sends that commit's `deploy/` directory to the instance and runs
`deploy/deploy.sh` there as root, which:

1. takes a snapshot of the database with `snapshot_db`, if the app is
   running;
2. installs the commit's `compose.yml`, `Caddyfile` and host scripts in
   `/opt/otzar`, reloading Caddy if its configuration changed;
3. pulls the image and starts the app with it; the entrypoint applies
   migrations before gunicorn starts;
4. waits up to 60 seconds for `/health/` to answer through Caddy;
5. removes older images, keeping the previous one, and prints how to roll
   back and the age of the newest backups.

Any failure before the health check stops the deploy with a non-zero exit and
says which image is still running. What is deployed is the commit's image,
never the working tree, so uncommitted changes cannot reach the instance.

`just deployed` prints the commit the instance runs and how many commits `main`
is ahead of it.

## Rolling back

After a deploy, `deploy.sh` prints two commands:

```bash
just rebuild --at <the moment before the deploy>
just deploy <the previous commit>
```

The first returns the database to its state before the deploy, which undoes
any migration the deploy applied, and discards what was entered since; see
[Rebuilding from a backup](administration.md#rebuilding-from-a-backup). The
second puts the previous image back. When the deploy applied no migration, the
second command alone is enough, and it keeps what was entered since. Every
published image stays in GHCR.

## Operating the app

| Command | What it does |
|---|---|
| `just manage <command> [args]` | Runs a management command in the app: `createsuperuser`, `reindex`, `clearsessions`, `axes_reset_username` |
| `just env-set KEY=value` | Changes a setting in the instance's `.env` and recreates the app with it |
| `just env-set KEY` | The same, asking for the value, which keeps a secret out of shell history |
| `just deploy-logs` | Follows the app's logs from the last 200 lines; arguments such as `--since 1h` pass to `docker compose logs` |
| `just backup-status` | Prints the age of the newest replica object and of the latest snapshot |
| `just maintenance on` / `off` | Shows or clears the maintenance page |
| `just rebuild ...` | Rebuilds the database from a backup |

`just env-set` refuses `OTZAR_IMAGE`, which `deploy.sh` sets to the image it
deploys.

## Where secrets live

The application's secrets (`SECRET_KEY`, `ANTHROPIC_API_KEY`,
`SITE_PASSWORD`) are in `/opt/otzar/.env` on the instance, readable only by
root. GitHub holds nothing that can reach the instance: `publish-image` uses
only the workflow's own token, to push to GHCR. A deploy runs on the owner's
SSH key.

To rotate the site password or the Anthropic key, run `just env-set
SITE_PASSWORD` or `just env-set ANTHROPIC_API_KEY` and type the new value.
