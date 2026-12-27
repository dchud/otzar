# Deployment

The deployed site is one container on one instance, behind Caddy, which
terminates TLS. The application's image is built by CI and pulled by the
instance; the instance builds nothing and holds no credential for GitHub.
Every command on this page runs from the owner's machine, in a checkout of
this repository, and reaches the instance over SSH.

The instance is an EC2 instance on Arm (Graviton) in AWS. It reaches its two
S3 buckets, one for images and one for the database's backups, through an
instance role, so no AWS key is stored anywhere. Litestream, which runs
inside the app's container, copies every change to the database into the
backup bucket as it happens, and a daily snapshot goes to the same bucket.

## Setting up the instance

This section sets up the instance in the AWS console and from the owner's
machine, ending with the first deploy. It is done once. Work through the
sections in order, and go on from a section only when its check passes.

The AWS account may hold other resources. Nothing here is shared with them:
every resource below has a name beginning with `otzar` and the tag `Project`
= `otzar`, so the console tells them apart at a glance. Wherever the console
offers **Tags** or **Add new tag**, add that tag.

### Values

| What | Value |
|---|---|
| Region | `<region>`, one region for everything |
| Site | `<site>`, a hostname on a domain whose DNS the owner controls |
| Instance | `otzar`: t4g.micro (Arm, 2 vCPUs, 1 GiB), Ubuntu Server 24.04 LTS |
| Root volume | 20 GiB, gp3, encrypted |
| Key pair | `otzar`, saved as `~/.ssh/otzar.pem` on the owner's machine |
| Security group | `otzar-web` |
| S3 buckets | two, named by the owner: `<media>` for images, `<backups>` for the database's backups |
| IAM policy and role | `otzar-s3`, attached to the role `otzar-ec2` |
| Tag | `Project` = `otzar`, on everything above |
| SSH alias | `otzar`, also `DEPLOY_HOST` in the local `.env` |
| Scheduled jobs | 07:30, 07:40 and 07:50 UTC; see [Scheduled jobs](#scheduled-jobs) |
| Automatic updates | installed 06:00–07:00 UTC; a restart at 08:30 UTC when an update needs one |

The steps write `<site>`, `<region>`, `<media>` and `<backups>` for values
that belong to the deployment rather than to the app. This repository is
public, so none of them is written in it: choose them before starting, keep
them in a password manager with the secrets, and
[Configuring](#configuring) asks for them. S3 bucket names are shared across
all AWS accounts, so each must be unused anywhere. Public access to the
buckets is blocked either way, but a name that is not published gives a
stranger nothing to send requests to.

The instance costs about $11 a month: about $6 for the t4g.micro, $3.65 for
its public IPv4 address, $1.60 for the volume, and cents for S3.

Before each EC2 section, set the region selector at the top right of the
console to `<region>`. IAM has no region.

### Before you start

- Anthropic console: a workspace named `otzar`, an API key in it for the
  instance, and a monthly spend limit on the workspace. `OCR_DAILY_CALL_CAP`
  bounds a retry loop inside the app; the spend limit bounds a leaked key.
- AWS Budgets: the account's budget alert covers everything in the account.
  Check that one exists, and that its amount leaves room for this instance.
- The DNS host for `<site>`'s domain: access to add a record.
- The image is public on GHCR; see [Publishing an image](#publishing-an-image).

### Key pair

1. EC2 console, **Network & Security** › **Key pairs** › **Create key pair**.
2. Name: `otzar`. Key pair type: **ED25519**. Private key file format:
   **.pem**. Choose **Create key pair**; the browser downloads `otzar.pem`.
3. On the owner's machine:

    ```sh
    mv ~/Downloads/otzar.pem ~/.ssh/otzar.pem
    chmod 600 ~/.ssh/otzar.pem
    ```

Check: `ls -l ~/.ssh/otzar.pem` shows `-rw-------`.

### Security group

1. EC2 console, **Network & Security** › **Security Groups** › **Create
   security group**.
2. Security group name: `otzar-web`. Description:
   `SSH from the owner, HTTP and HTTPS from anywhere`. VPC: the default VPC.
3. Under **Inbound rules**, choose **Add rule** three times and fill in:

    | Type | Port range | Source |
    |---|---|---|
    | SSH | 22 | My IP |
    | HTTP | 80 | Anywhere-IPv4 (0.0.0.0/0) |
    | HTTPS | 443 | Anywhere-IPv4 (0.0.0.0/0) |

4. Leave **Outbound rules** as they are: all traffic.
5. Choose **Create security group**.

**My IP** fills in the owner's public address at that moment. When it
changes, SSH to the instance times out: edit the SSH rule and choose **My IP**
again. Port 80 stays open for Let's Encrypt's validation and for Caddy's
redirect to HTTPS.

Check: the group's **Inbound rules** tab lists the three rules.

### S3 buckets

Create each bucket the same way, first `<media>`, then `<backups>`:

1. S3 console, **Create bucket**.
2. AWS Region: `<region>`. Bucket type: **General purpose**. Bucket name:
   the bucket's name.
3. Object Ownership: **ACLs disabled (recommended)**.
4. Block Public Access settings for this bucket: **Block all public access**
   checked.
5. Bucket Versioning: **Enable**.
6. Default encryption: **Server-side encryption with Amazon S3 managed keys
   (SSE-S3)**. Bucket Key: **Enable**.
7. Choose **Create bucket**.

Two buckets rather than one: the app hands out links into the media bucket,
and the backups must never be reachable that way.

Versioning keeps an object's earlier version when it is overwritten or
deleted. The lifecycle rules below remove those versions after a while;
without them, every file Litestream replaces would be kept for good. Each
rule is made the same way: open the bucket, **Management** tab, **Create
lifecycle rule**, give the name and scope, check the actions listed, fill
in the days, and choose **Create rule**. A scope of all objects needs its
acknowledgement checked; a prefix scope is **Limit the scope of this rule
using one or more filters**, with the prefix given.

On `<media>`:

| Rule name | Scope | Actions |
|---|---|---|
| `expire-noncurrent` | all objects | **Permanently delete noncurrent versions of objects**: `30` days. **Delete expired object delete markers or incomplete multipart uploads**: both checked, `7` days for incomplete uploads. |
| `expire-noncurrent-staging` | prefix `staging/` | **Permanently delete noncurrent versions of objects**: `1` day. |

A photograph the staging sweep deletes, or one discarded on the scanning page,
then stays recoverable for about a day rather than thirty. Where two rules
cover an object, S3 applies the shorter period.

On `<backups>`:

| Rule name | Scope | Actions |
|---|---|---|
| `expire-noncurrent` | all objects | **Permanently delete noncurrent versions of objects**: `30` days. **Delete expired object delete markers or incomplete multipart uploads**: both checked, `7` days for incomplete uploads. |
| `expire-snapshots` | prefix `snapshots/` | **Expire current versions of objects**: `35` days. |
| `expire-monthly` | prefix `monthly/` | **Expire current versions of objects**: `400` days. |

The replica under `litestream/` gets no expiry rule. Litestream removes old
files only under the path it is writing to; a path that `just rebuild` moves
replication away from stays until it is removed by hand (see
[Rebuilding from a backup](administration.md#rebuilding-from-a-backup)), after
which the noncurrent-version rule clears it. The console allows expired delete
markers to be removed only in a rule that expires no current versions, which
is why the rules are split this way.

Check: each bucket's **Properties** tab shows Bucket Versioning **Enabled**,
its **Permissions** tab shows Block all public access **On**, and its
**Management** tab lists its rules.

### IAM policy and role

The instance gets its AWS access from a role, so no AWS key is stored on it.
The app and Litestream run in the container and use the role from there. The
policy lets them do what they need with the two buckets and nothing else:
read, write and delete images; read the backups; write the replica, the
daily snapshots and the monthly copies; and delete only replica files, which
Litestream prunes. Nothing the instance runs can delete a snapshot, and no
version of anything can be removed except by the lifecycle rules.

1. IAM console, **Policies** › **Create policy**.
2. Policy editor: **JSON**. Replace the contents with this, with the bucket
   names in place of `<media>` and `<backups>`:

    ```json
    {
      "Version": "2012-10-17",
      "Statement": [
        {
          "Sid": "ListBothBuckets",
          "Effect": "Allow",
          "Action": ["s3:ListBucket", "s3:GetBucketLocation"],
          "Resource": ["arn:aws:s3:::<media>", "arn:aws:s3:::<backups>"]
        },
        {
          "Sid": "ReadWriteAndDeleteImages",
          "Effect": "Allow",
          "Action": [
            "s3:GetObject",
            "s3:PutObject",
            "s3:DeleteObject",
            "s3:AbortMultipartUpload"
          ],
          "Resource": "arn:aws:s3:::<media>/*"
        },
        {
          "Sid": "ReadBackups",
          "Effect": "Allow",
          "Action": "s3:GetObject",
          "Resource": "arn:aws:s3:::<backups>/*"
        },
        {
          "Sid": "WriteBackups",
          "Effect": "Allow",
          "Action": ["s3:PutObject", "s3:AbortMultipartUpload"],
          "Resource": [
            "arn:aws:s3:::<backups>/litestream/*",
            "arn:aws:s3:::<backups>/snapshots/*",
            "arn:aws:s3:::<backups>/monthly/*"
          ]
        },
        {
          "Sid": "PruneTheReplica",
          "Effect": "Allow",
          "Action": "s3:DeleteObject",
          "Resource": "arn:aws:s3:::<backups>/litestream/*"
        }
      ]
    }
    ```

3. Choose **Next**. Policy name: `otzar-s3`. Description:
   `Access for the otzar instance to its media and backup buckets`. Add the
   tag. Choose **Create policy**.
4. IAM console, **Roles** › **Create role**.
5. Trusted entity type: **AWS service**. Service or use case: **EC2**. Use
   case: **EC2**. Choose **Next**.
6. Permissions policies: search for `otzar-s3` and check it. Choose **Next**.
7. Role name: `otzar-ec2`. Add the tag. Choose **Create role**.

Check: the role `otzar-ec2` lists `otzar-s3` under **Permissions policies**,
and nothing else.

### EC2 instance

The volume is encrypted by the region's EBS encryption default. Check: EC2
console, **Settings**, **Data protection and security** tab, shows EBS
encryption by default as enabled. If it does not, choose **Manage**, tick
**Enable**, and choose **Update EBS encryption**.

1. EC2 console, **Instances** › **Launch instances**.
2. Name: `otzar`. Choose **Add additional tags** and add the tag, for
   **Instances** and **Volumes**.
3. Application and OS Images: **Quick Start**, **Ubuntu**. Amazon Machine
   Image: **Ubuntu Server 24.04 LTS (HVM), SSD Volume Type**. Architecture:
   **64-bit (Arm)**.
4. Instance type: **t4g.micro**.
5. Key pair (login): **otzar**.
6. Network settings, **Edit**: VPC: the default VPC. Subnet: **No
   preference**. Auto-assign public IP: **Enable**. Firewall (security
   groups): **Select existing security group**, then `otzar-web`.
7. Configure storage: `20` GiB, **gp3**.
8. Advanced details:
    - IAM instance profile: `otzar-ec2`
    - Termination protection: **Enable**
    - Metadata accessible: **Enabled**
    - Metadata version: **V2 only (token required)**
    - Metadata response hop limit: `2`
    - Credit specification: **Standard**
9. Choose **Launch instance**.

The hop limit is 2 because the app reaches the role from inside its
container, on Compose's network, where a request to the instance metadata
service takes one hop more than the host's own; at 1 the app gets no
credentials and can store no images. Any process in the container can
therefore use the role, which is what the policy above limits.

With **Standard** credits, sustained load slows the instance to its baseline
once its CPU credits run out, rather than buying more; the bill stays fixed.

Check: **Instances** shows `otzar` as **Running**, and its **Status check**
column shows every check passed. Select it: its **Storage** tab lists the
root volume with **Encrypted** `Yes`.

`No` there means the instance was launched with encryption by default off.
A volume cannot be encrypted in place, so replace it with an encrypted copy:

1. Turn encryption by default on, as above.
2. On the **Storage** tab, open the volume and choose **Actions** › **Create
   snapshot**. Wait until **Snapshots** shows it **Completed**.
3. Select `otzar`, then **Actions** › **Monitor and troubleshoot** ›
   **Replace root volume**, restoring from that snapshot, with **Delete
   replaced root volume** unchecked. The instance restarts on the new volume,
   which is encrypted because encryption by default is now on.
4. Check the **Storage** tab again. Then delete the old volume, which
   **Volumes** lists as **Available**, and the snapshot.

AWS describes the task in
[Replace a root volume](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/replace-root.html).

### Elastic IP and DNS

1. EC2 console, **Network & Security** › **Elastic IPs** › **Allocate Elastic
   IP address**. Network border group: `<region>`. Public IPv4 address pool:
   **Amazon's pool of IPv4 addresses**. Add the tag, and the tag `Name` =
   `otzar`. Choose **Allocate**.
2. Select the new address, then **Actions** › **Associate Elastic IP
   address**. Resource type: **Instance**. Instance: `otzar`. Private IP
   address: the one offered. Choose **Associate**.
3. At the DNS host for `<site>`'s domain, add a record. Type: `A`. Name:
   `<site>` without the domain, such as `catalog` for `catalog.example.org`.
   Value: the Elastic IP address. TTL: `300`.

No `AAAA` record: the address is IPv4 only.

Check, on the owner's machine: `dig +short <site>` prints the
Elastic IP address. A new record can take a few minutes to appear. Caddy asks
Let's Encrypt for the certificate at the first deploy, and repeated failures
there count against a rate limit, so this check comes first.

### The server

On the owner's machine, add the instance to `~/.ssh/config`, with the Elastic
IP address in place of `203.0.113.10`:

```text
Host otzar
    HostName 203.0.113.10
    User ubuntu
    IdentityFile ~/.ssh/otzar.pem
```

and add `DEPLOY_HOST=otzar` to the `.env` of the checkout.

Before connecting, find the instance's host key: EC2 console, select
`otzar`, **Actions** › **Monitor and troubleshoot** › **Get system log**, and
find the `ED25519` line between `BEGIN SSH HOST KEY FINGERPRINTS` and `END
SSH HOST KEY FINGERPRINTS`. Then `ssh otzar`, and answer `yes` only if the
fingerprint it shows is the same. Disconnect.

Then, on the owner's machine:

```sh
just setup-host
```

`scripts/setup-host.sh` sends the `deploy/` directory from the head of `main`
on GitHub to `/opt/otzar` on the instance and runs `deploy/setup.sh` there as
root. That installs every pending update, Docker Engine and its Compose
plugin from Docker's apt repository, and Caddy from Caddy's, at the version
the [rehearsal](development.md#checking-a-change-to-the-deployment) runs,
held there. It points Caddy at `/opt/otzar/Caddyfile` with only
`/opt/otzar/caddy.env` for an environment, and leaves Caddy
stopped until the first deploy. It adds a 1 GiB swap file, has
unattended-upgrades install Docker's updates as well as Ubuntu's and restart
the instance at 08:30 UTC when one needs it, and creates `/opt/otzar/data`
for the database. It ends with `setup: done`, and before that says if a
restart is needed: then run `ssh otzar sudo reboot` and wait a minute. Running
it again changes nothing already in place.

Check, on the owner's machine:

```sh
ssh otzar 'swapon --show && sudo docker run --rm amazon/aws-cli s3 ls s3://<media> --region <region> && echo "a container can use the role" && sudo docker image rm amazon/aws-cli'
```

With `<media>` and `<region>` filled in, it lists `/swapfile` and ends with
`a container can use the role`; the empty bucket lists nothing before that.
"Unable to locate credentials" means the instance has no instance profile, or
a hop limit of 1 (see [EC2 instance](#ec2-instance)): select the instance,
then **Actions** › **Instance settings** › **Modify instance metadata
options**. "AccessDenied" means the policy names a different bucket.

Then check that the catalogs answer from AWS. Some catalogs throttle or block
cloud address ranges, which no code can fix, so this comes before going on:

```sh
ssh otzar 'for url in https://nli.alma.exlibrisgroup.com/view/sru/972NNL_INST http://lx2.loc.gov:210/LCDB https://services.dnb.de/sru/dnb https://sru.k10plus.de/opac-de-627 https://upenn.alma.exlibrisgroup.com/view/sru/01UPENN_INST https://umn.alma.exlibrisgroup.com/view/sru/01UMN_INST https://viaf.org/viaf/search https://openlibrary.org/api/books https://covers.openlibrary.org/b https://api.anthropic.com; do echo "$(curl -s -o /dev/null -m 15 -w "%{http_code}" "$url") $url"; done'
```

Each line starts with an HTTP status; `000` means no answer within 15 seconds.
Run the same loop on the owner's machine, without `ssh otzar`, and compare:
the bare URLs draw a `403` or `404` from some services either way. A line that
differs, or a `000` that persists, is a service treating AWS differently; stop
there, since the app cannot reach that service from this instance.

### Configuring

```sh
just configure
```

This runs `deploy/configure.sh` on the instance, which writes
`/opt/otzar/.env`, readable only by root. It asks first for the deployment's
values, showing them as they are typed:

- `<site>`, which becomes `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`.
- `<region>`, `<media>` and `<backups>`: `AWS_S3_REGION`,
  `AWS_S3_MEDIA_BUCKET` and `AWS_S3_BACKUP_BUCKET`.
- `TIME_ZONE`, where the site's day begins and ends, which the daily OCR
  cap counts by. Left empty, it is `UTC`.

Then it asks for four values it does not show, each twice, and again if
the two answers differ:

- `SITE_PASSWORD`, which visitors enter before they reach the login page.
  Left empty, a password is generated and printed once.
- `ANTHROPIC_API_KEY`, the key from the `otzar` workspace. Left empty, the
  site has no OCR until it is set with `just env-set ANTHROPIC_API_KEY`.
- `BACKUP_PING_URL` and `STAGING_SWEEP_PING_URL`, the dead-man's-switch
  checks for the [scheduled jobs](#scheduled-jobs). Either can be left
  empty, and `just configure` then says that a failed run will be recorded
  only on the instance; [Check-ins](#check-ins) sets them up later.

Keep all of these in a password manager: they are what a new `.env` needs
that `configure.sh` cannot supply. Everything else in the file is generated,
such as `SECRET_KEY`, or is one of the app's own settings, the same for every
deployment, such as `CLAUDE_MODEL`. The file holds no AWS key. `just
configure` refuses to replace an existing `.env`; change one setting with
`just env-set`.

### First deploy

```sh
just deploy
```

The output includes `deploy: no image deployed before; no snapshot to take`,
`deploy: scheduled jobs installed`, and `deploy: https://<site>/health/
answers`. Caddy starts for the first
time and obtains the certificate from Let's Encrypt; the entrypoint creates
the empty database. Production starts empty: no local data is carried over.

Check, on the owner's machine:

```sh
curl -sS -o /dev/null -w '%{http_code}\n' https://<site>/health/
curl -sS -o /dev/null -w '%{http_code}\n' http://<site>/
```

with `<site>` filled in.

The first prints `200`; curl fails instead if the certificate is not valid.
The second prints `308`, Caddy's redirect to HTTPS. If the certificate fails,
`ssh otzar journalctl -u caddy -n 50` shows Let's Encrypt's reason; the usual
causes are a DNS record that does not point at the Elastic IP address and
port 80 closed in the security group.

Then create the first account and check the rest:

1. `just manage createsuperuser`, answering its prompts.
2. Open the site, enter the site password, sign in, and add one record. Scan
   a title page from a phone, and check that its photograph shows on the
   computer's title page screen, under **Photos to review**: the image comes
   from the media bucket through a presigned link. It reaches the review
   queue once it has been read.
3. `just backup-status` shows a replica object written in the last few
   minutes.
4. `ssh otzar systemctl list-timers 'otzar-*'` lists three timers.
5. Run the snapshot once, watching memory as it test-restores:

    ```sh
    ssh otzar 'sudo systemctl start --no-block otzar-task@snapshot; sleep 20; free -m; sleep 40; journalctl -u otzar-task@snapshot -n 20 --no-pager'
    ```

    `free -m` shows how much of the 1 GiB and the swap the app and the test
    restore use together. The journal ends with the test restore's report
    and `Finished otzar-task@snapshot.service`.
6. Set up the [check-ins](#check-ins), so that a failure reaches you.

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

1. takes a snapshot of the database with `snapshot_db --no-ping`, if the app
   is running, and stops if that fails;
2. installs the commit's `compose.yml`, `Caddyfile` and host scripts in
   `/opt/otzar`, reloading Caddy if its configuration changed, and installs
   the [scheduled jobs](#scheduled-jobs)' units and timers;
3. pulls the image, prints how to roll back, and starts the app with the
   image; the entrypoint checks the replica, restores the database if it is
   missing, applies migrations and rebuilds the search index before gunicorn
   starts;
4. prints each of those steps as the app reaches it, for up to 15 minutes,
   since migrating and rebuilding the index take longer as the catalog grows,
   then waits up to 60 seconds for `/health/` to answer through Caddy; an
   image whose entrypoint reports no steps, as an older one in a rollback may
   be, is followed by `/health/` alone;
5. removes older images, keeping the previous one, and prints the age of the
   newest backups and, again, how to roll back.

Any failure before the start stops the deploy with a non-zero exit and says
which image is still running. If the app exits during its start, the start
runs past its limit, or `/health/` does not answer, the new image stays in
place, and the script says to read `just deploy-logs` before rolling back and
prints how to roll back: a start that is slow but working needs no rollback.
What is deployed is the commit's image, never the working tree, so uncommitted
changes cannot reach the instance.

A failed snapshot means that the app or its backups have a problem. To deploy
the commit that fixes it, leave the snapshot out:

```bash
just deploy --no-snapshot            # the head of main on GitHub
just deploy --no-snapshot 1a2b3c4    # a given commit on main
```

`just deployed` prints the commit the instance runs and how many commits `main`
is ahead of it.

## Rolling back

Before it starts the new image, and again when it finishes, `deploy.sh` prints
two commands:

```bash
just deploy --no-snapshot <the previous commit>
just rebuild --at <the moment before the deploy>
```

The first puts the previous image back. When the deploy applied no migration,
it is enough, and it keeps what was entered since.

The second returns the database to its state before the deploy, which undoes
any migration the deploy applied, and discards what was entered since; see
[Rebuilding from a backup](administration.md#rebuilding-from-a-backup). Run it
second even if the first command reports that the site does not answer, which
can happen while an older image has a newer database. In the other order the
newer image would start on the restored database and migrate it again.

`--no-snapshot` keeps the snapshot taken before the deploy: a day keeps only
its last one. A deploy with that option does not print the two commands, so the
moment printed by the deploy being undone is the only one to use. Every
published image stays in GHCR.

## Security headers

Django sends every page a Content-Security-Policy (`SECURE_CSP` in
`otzar/settings.py`) and a Permissions-Policy that allows the camera to the
site's own pages and nothing else (`otzar/middleware.py`). The policy's
`img-src` names the media bucket's address, worked out from
`AWS_S3_MEDIA_BUCKET`, `AWS_S3_REGION` and `AWS_S3_ENDPOINT_URL`, so a change
to any of those takes effect, for images too, when the app restarts.

Caddy sends `Strict-Transport-Security: max-age=31536000` on every response,
its own 502, 413 and maintenance pages among them, and drops the copy Django
sends. A browser that has seen it uses only HTTPS for the site for a year, so
the site cannot go back to plain HTTP for its visitors. The value is set in
two places, `SECURE_HSTS_SECONDS` in `otzar/settings.py` and
`deploy/Caddyfile`, and a test fails if they differ.

To see the headers as sent, with `<site>` filled in:

```sh
curl -sSI https://<site>/health/
```

## Updating Caddy, Litestream, uv and Python

Dependabot opens a pull request when a new uv image is published, from the
`FROM ghcr.io/astral-sh/uv` line in the `Dockerfile`. It does not propose a
new Python version for `python:3.13-slim`: `.python-version`,
`pyproject.toml` and the workflows name the version too, and a move to the
next one changes them all in one pull request. Each image build pulls the
current `3.13-slim`, with Python's patch releases and Debian's security
fixes, and an image is built only for a commit merged to `main`: a fix in
the base image reaches the site with the next merge and deploy, and nothing
reports that one is waiting.

Caddy and Litestream are not tracked by anything. Check their release pages
once a month, and when an advisory names either:
<https://github.com/caddyserver/caddy/releases> and
<https://github.com/benbjohnson/litestream/releases>.

To update Caddy:

1. Set `CADDY_VERSION` in `deploy/setup.sh` and the `caddy:` image in
   `scripts/rehearsal/compose.yml` to the new version.
2. `just rehearse up`, and check the site at `https://otzar.localhost`, the
   maintenance page (`just rehearse maintenance on`, then `off`) and the
   headers above.
3. Merge, then `just setup-host`, which installs that version on the
   instance and holds it there. `ssh otzar caddy version` shows it.

To update Litestream:

1. Set `LITESTREAM_VERSION` in the `Dockerfile`, and the two
   `LITESTREAM_SHA256_*` values to the SHA-256 of the release's
   `litestream-<version>-linux-x86_64.tar.gz` and
   `litestream-<version>-linux-arm64.tar.gz`, from the release's checksums
   file or from `shasum -a 256` on each download.
2. `just rehearse up`, add a record, then `just rehearse rebuild --latest`
   to restore from the replica the new version wrote, and check the record
   is there.
3. Merge, which publishes the image, then `just deploy`.

## Operating the app

| Command | What it does |
|---|---|
| `just manage <command> [args]` | Runs a management command in the app: `createsuperuser`, `reindex`, `clearsessions`, `axes_reset_username` |
| `just env-set KEY=value` | Changes a setting in the instance's `.env` and recreates the app with it |
| `just env-set KEY` | The same, asking for the value without showing it, twice, which keeps a secret out of shell history |
| `just deploy-logs` | Follows the app's logs from the last 200 lines; arguments such as `--since 1h` pass to `docker compose logs` |
| `just backup-status` | Prints the free disk space, whether each check URL is set, and the age of the newest replica object and of the latest snapshot |
| `just maintenance on` / `off` | Shows or clears the maintenance page |
| `just rebuild ...` | Rebuilds the database from a backup |

`just env-set` refuses `OTZAR_IMAGE`, which `deploy.sh` sets to the image it
deploys. It takes a secret only by asking for it: `SECRET_KEY`,
`SITE_PASSWORD`, `ANTHROPIC_API_KEY`, `BACKUP_PING_URL` and
`STAGING_SWEEP_PING_URL` given as `KEY=value` are refused before anything is
sent to the instance, since the value would be in the instance's log of the
command, as well as in shell history.

## Scheduled jobs

Three jobs run daily on the instance, each from a systemd timer that
`deploy.sh` installs from `deploy/systemd/`:

| Job | Time (UTC) | What it runs |
|---|---|---|
| `clearsessions` | 07:30 | `manage.py clearsessions`: deletes expired sessions, which Django removes only when this runs |
| `staging-sweep` | 07:40 | `manage.py cleanup_staging --apply`: deletes discarded scans and orphaned staging images older than `STAGING_RETENTION_DAYS`, and moves any title page photograph a cut-off request left on a confirmed scan to its record; pings `STAGING_SWEEP_PING_URL` |
| `snapshot` | 07:50 | `manage.py snapshot_db`: uploads the daily snapshot and test-restores the replica; pings `BACKUP_PING_URL` |

They run after the day's automatic updates and before the 08:30 restart that
an update can need. A job missed while the instance was stopped runs as soon
as it starts again.

Each timer starts `otzar-task@<job>.service`, which runs `/opt/otzar/app.sh
task <job>`, so a job run by hand is the same as the timer's run:

```sh
ssh otzar systemctl list-timers 'otzar-*'               # when each runs next
ssh otzar sudo systemctl start otzar-task@staging-sweep  # run one now
ssh otzar journalctl -u otzar-task@staging-sweep -n 50   # its output
ssh otzar systemctl --failed                             # any failed run
```

A run's output stays in the instance's journal. With a ping URL set, the
check service behind it alerts when a success ping is late, which covers a
job that failed and a timer that stopped firing. Without one,
`systemctl --failed` on the instance is the only record of a failed run, and
`manage.py check` warns (`otzar.W002`, `otzar.W003`).

## Check-ins

The instance sends no alerts itself. A failure reaches the owner through two
outside services, set up once:

- A dead-man's-switch service, such as healthchecks.io, for the two daily
  jobs. Each job requests its check's URL after a good run, and the URL with
  `/fail` appended after a bad one. The service alerts when a success ping is
  late or a failure ping arrives, so a timer that stopped firing is caught as
  well as a failed run. The snapshot also fails when the disk that holds the
  database has less than `DISK_FREE_MIN_MB` free, so a filling disk is
  reported through the same check.
- An uptime monitor that requests `https://<site>/health/` every few minutes
  and alerts on anything but `200`. It catches what the daily jobs cannot: the
  instance stopped, the app's container restarting without end (Caddy
  answers `502`), the database unreadable (`503`), and a DNS or certificate
  problem. A dead-man's-switch service only waits for pings and requests
  nothing, so this is a second service, such as UptimeRobot.

To set them up:

1. At the dead-man's-switch service, make two checks, one for the snapshot
   and one for the staging sweep, each with a period of one day, a grace time
   of two hours and an email alert.
2. Put their URLs on the instance. Without `=value`, `just env-set` asks for
   each, which keeps it out of shell history and the instance's logs:

    ```sh
    just env-set BACKUP_PING_URL
    just env-set STAGING_SWEEP_PING_URL
    ```

3. `just backup-status` shows both as `set`.
4. Run each job once, and check that its ping arrives at the service:

    ```sh
    ssh otzar sudo systemctl start otzar-task@staging-sweep
    ssh otzar sudo systemctl start otzar-task@snapshot
    ```

5. At the uptime monitor, add an HTTP check of `https://<site>/health/` every
   five minutes, with an email alert.

## Where secrets live

The application's secrets (`SECRET_KEY`, `ANTHROPIC_API_KEY`,
`SITE_PASSWORD` and the ping URLs) are in `/opt/otzar/.env` on the instance,
readable only by root. There is no AWS key: the app and Litestream use the
instance role, whose credentials are temporary and come from the instance
itself. GitHub holds nothing that can reach the instance: `publish-image` uses
only the workflow's own token, to push to GHCR. A deploy runs on the owner's
SSH key.

To rotate the site password or the Anthropic key, run `just env-set
SITE_PASSWORD` or `just env-set ANTHROPIC_API_KEY` and type the new value.
