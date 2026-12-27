# Administration guide

System administration reference for the otzar catalog application.

## Configuration reference

All configuration is via environment variables, loaded from the `.env` file
beside `manage.py` or set in the environment of the running process; a
variable set in the environment wins over the file. No other `.env` is read,
such as one in a directory above. See `.env.example` for a template. A
setting left empty takes its default.

### Django core

| Variable | Required | Default | Description |
|---|---|---|---|
| `SECRET_KEY` | Yes (production) | Insecure dev fallback | Django secret key. With `DEBUG` false the app refuses to start on the fallback or an empty value. Generate with: `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"` |
| `DEBUG` | No | `false` | `true` for local development, as `.env.example` sets it. Accepts `true`, `1`, `yes` (case-insensitive); anything else, or no value, is false. The container image refuses to start with it true unless `ALLOW_DEBUG` is also true. |
| `ALLOW_DEBUG` | No | (empty) | `true` lets the container image start with `DEBUG` true, which it otherwise refuses: with `DEBUG` on, a failing page shows the visitor the settings and source, and the HTTPS cookie and HSTS settings are off. For a container run on purpose to see a fault, never for the site. |
| `ALLOWED_HOSTS` | No | `localhost,127.0.0.1` | Comma-separated list of hostnames the app will serve. In production, set to the hostname the site is served from. |
| `CSRF_TRUSTED_ORIGINS` | No | (empty) | Comma-separated list of origins for CSRF validation. Set to the full site URL including scheme (e.g. `https://catalog.example.org`). |
| `DATA_DIR` | No | Project root | Directory for the SQLite database, the caches, and media files. In production, point it at storage that survives a restart or a rebuilt container. Locally, defaults to the project directory. A relative path is taken from the project directory, not from where the command was started. |
| `TIME_ZONE` | No | `UTC` | IANA time zone name for the site, e.g. `America/New_York`. Sets where a day begins and ends -- the daily OCR cap resets at midnight in this zone -- and how times are shown. Stored timestamps are UTC whatever this is set to, so changing it moves no data. The app refuses to start on a name it does not recognize. |
| `FORWARDED_ALLOW_IPS` | Yes (production) | `127.0.0.1` | Address of the reverse proxy, read by `entrypoint.sh` and passed to gunicorn's `--forwarded-allow-ips`. Gunicorn passes `X-Forwarded-*` headers through to Django only from this address. With the proxy on the host and the app in a container, set it to the Docker bridge address the proxy's requests arrive from. |

### Title page OCR through the Anthropic API

| Variable | Required | Default | Description |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | For title page scanning | (none) | Anthropic API key. Required only if using title page photograph/OCR ingest. Not needed for ISBN scan or manual entry. |
| `CLAUDE_MODEL` | No | `claude-sonnet-5-6` | Model that reads title pages. |
| `OCR_EFFORT` | No | `medium` | How much the model thinks before it answers a title page: `low`, `medium`, `high`, `xhigh` or `max`, or `none` to send no effort, for a model that takes none. Higher is slower and costs more. Any other value stops the app at startup. |
| `OCR_DAILY_CALL_CAP` | No | `500` | Title pages that can be read in a day, across all users. The day ends at midnight in `TIME_ZONE`. A whole number, 1 or more; anything else stops the app at startup. |

### Media storage on S3

Uploaded images are stored in `DATA_DIR/media` unless `AWS_S3_MEDIA_BUCKET` is
set, in which case they go to that bucket. The bucket is private: every image
link the app renders is a presigned URL, valid for six hours. A URL signed with
an instance role's temporary credentials stops working when those credentials
expire, which can be sooner; reloading the page signs new ones.

| Variable | Required | Default | Description |
|---|---|---|---|
| `AWS_S3_MEDIA_BUCKET` | No | (none) | S3 bucket for uploaded images. Unset keeps media on the local filesystem. |
| `AWS_S3_REGION` | No | `us-east-1` | Region of the bucket. |
| `AWS_ACCESS_KEY_ID` | With a bucket | (none) | Access key for the bucket, read by boto3. Can be omitted on a host with an instance role. |
| `AWS_SECRET_ACCESS_KEY` | With a bucket | (none) | Secret for that key. |
| `AWS_S3_ENDPOINT_URL` | No | (none) | Endpoint of another S3-compatible service, such as the local rehearsal's stand-in. Unset uses AWS. |

### Database backups

The container image replicates the database with Litestream and takes a daily
snapshot; see [Backup and restore](#backup-and-restore). Both use the region,
endpoint and credentials of the media bucket above.

| Variable | Required | Default | Description |
|---|---|---|---|
| `AWS_S3_BACKUP_BUCKET` | Yes (production) | (none) | Bucket for the Litestream replica and the snapshots. Read by `entrypoint.sh`, which starts Litestream only when it is set, and by `snapshot_db` and `fetch_snapshot`. Never served to browsers. |
| `LITESTREAM_REPLICA_PATH` | No | `litestream/db` | Key prefix of the replica in the backup bucket. Read by `entrypoint.sh` and `snapshot_db`. Changed only by `just rebuild`, which writes a new path. |
| `LITESTREAM_MODE` | No | `replicate` | `replicate` restores a missing database and replicates every change. `restore-only` restores a missing database and serves without replicating, for an instance that must not write into production's replica, such as a restore drill. `off` does neither. `snapshot_db` tests the replica only under `replicate`. |
| `BACKUP_PING_URL` | No | (none) | Check URL at a dead-man's-switch service such as healthchecks.io. `snapshot_db` requests it after a good run and requests it with `/fail` appended after a failed one. Unset, nothing is pinged, and with `DEBUG` false `manage.py check` warns (`otzar.W002`). Anyone holding the URL can send the success ping and silence the alert, so treat it as a secret. |
| `DISK_FREE_MIN_MB` | No | `1024` | Free space, in megabytes, on the disk that holds the database, below which `snapshot_db` fails and requests `BACKUP_PING_URL` with `/fail`. A whole number, 0 or more; anything else stops the app at start. |

### Staging sweep

`cleanup_staging` deletes discarded scans and orphaned staging images; see
[`cleanup_staging`](#cleanup_staging).

| Variable | Required | Default | Description |
|---|---|---|---|
| `STAGING_RETENTION_DAYS` | No | `30` | Days a discarded scan, and a staged image nothing references, are kept before `cleanup_staging` deletes them. The review queue states the same period beside Discard. A whole number, 1 or more; anything else stops the app at startup. |
| `STAGING_SWEEP_PING_URL` | No | (none) | Check URL at a dead-man's-switch service. `cleanup_staging --apply` requests it after a clean sweep and requests it with `/fail` appended after a failed one; a run without `--apply` pings nothing. Unset, with `DEBUG` false, `manage.py check` warns (`otzar.W003`). Treat it as a secret, as `BACKUP_PING_URL`. |

### SRU catalog endpoints

| Variable | Required | Default | Description |
|---|---|---|---|
| `SRU_NLI_URL` | No | `https://nli.alma.exlibrisgroup.com/view/sru/972NNL_INST` | National Library of Israel SRU endpoint. |
| `SRU_LC_URL` | No | `http://lx2.loc.gov:210/LCDB` | Library of Congress SRU endpoint. |
| `SRU_DNB_URL` | No | `https://services.dnb.de/sru/dnb` | Deutsche Nationalbibliothek SRU endpoint. |
| `SRU_K10PLUS_URL` | No | `https://sru.k10plus.de/opac-de-627` | K10plus union catalog SRU endpoint. |
| `SRU_PENN_URL` | No | `https://upenn.alma.exlibrisgroup.com/view/sru/01UPENN_INST` | University of Pennsylvania Libraries SRU endpoint. |
| `SRU_UMN_URL` | No | `https://umn.alma.exlibrisgroup.com/view/sru/01UMN_INST` | University of Minnesota Libraries SRU endpoint. |
| `SRU_VIAF_URL` | No | `https://viaf.org/viaf/search` | VIAF authority search endpoint. |
| `SRU_REQUEST_DELAY` | No | `1` | Seconds from one request to a catalog to the next, within each worker process. VIAF waits 3 unless this is set. |

### Open Library

An ISBN that no catalog has is looked up in Open Library, and a record's cover
comes from Open Library's Covers API.

| Variable | Required | Default | Description |
|---|---|---|---|
| `COVER_API_URL` | No | `https://covers.openlibrary.org/b` | Address of the Covers API. A cover is looked up there when a record is added from a search's candidate, and by [`fetch_covers`](#fetch_covers). |
| `OPEN_LIBRARY_CONTACT` | No | (empty) | A contact, usually an email address, that requests to Open Library give in their User-Agent: `otzar (<contact>)`. Open Library asks an application to name itself and give a contact. Empty, the User-Agent is `otzar` alone. |

### Site settings

| Variable | Required | Default | Description |
|---|---|---|---|
| `RECORD_ID_PREFIX` | No | `otzar-` | Prefix for generated record identifiers (e.g. `otzar-3f8a`). Change this if deploying for a different community. |
| `SITE_PASSWORD` | No | (empty) | If set, every page requires this password before access, including the login pages. Logged-in users pass without it. The health check, `/robots.txt` and the phone handoff URL are exempt. Leave it empty to turn the gate off; with `DEBUG` false, `manage.py check` then warns (`otzar.W001`). |


## Routine operations

### Creating user accounts

Cataloger accounts are standard Django user accounts. Create them in one of two
ways:

**Via Django admin** (preferred for ongoing use): Log in at `/admin/`, go to
Users, and add a new user. Staff status is not required for cataloging; any
authenticated user can access ingest features. Staff status opens the admin and
allows records to be deleted, but not on a phone signed in with the QR code,
where every account has only a cataloger's access. Deleting a record deletes
its cover and the photographs of its title page.

**Via command line** (initial setup). On the deployed site, from the
owner's machine:

```bash
just manage createsuperuser
```

which runs the command in the app container on the instance and asks for the
username and password there. On a local checkout:

```bash
uv run python manage.py createsuperuser
# or with just:
just createsuperuser
```

On the deployed site, create the first administrator this way and every
cataloger in the admin. Send each cataloger the site address, the site
password and their own login.

### Password resets and lockouts

A logged-in user changes their own password at `/accounts/password_change/`,
under **Change password** in the account menu. The app sends no email, so
there is no self-service reset of a forgotten password. An administrator sets
a new password in the admin: open Users, choose the user, and use the password
form linked from the Password field.

Five failed logins for one username from one address lock that username out
from that address for an hour, on both the site login and the admin login.
Other usernames, and the same username from another address, are not affected.
A successful login clears the count. To clear a lockout on the deployed site
before the hour is up:

```bash
just manage axes_reset_username <username>
# or every lockout at once:
just manage axes_reset
```

On a local checkout, run each `just manage` command on this page as
`uv run python manage.py`, with the same arguments.

The lockout period is `AXES_COOLOFF_TIME` in `otzar/settings.py`; the lockout
page, `templates/registration/lockout.html`, states it too.

With `SITE_PASSWORD` set, both login pages sit behind the site password gate,
so only someone who holds the shared password can reach them.

Ten wrong site passwords from one address block that address at the gate for an
hour after the last one. Logged-in users at that address are not affected, and
the right password clears the count. The counts are kept in a cache of their
own, in `DATA_DIR/gate/`, not in the database or with the catalog responses. To
clear them before the hour is up:

```bash
just manage shell -c \
  "from django.core.cache import caches; caches['gate'].clear()"
```

The limits are `MAX_WRONG_PASSWORDS` and `WRONG_PASSWORD_WAIT` in
`otzar/middleware.py`.

### Setting or clearing the site-wide password

The site-wide password is controlled entirely by the `SITE_PASSWORD`
environment variable, read at startup.

- **Set it**: Add `SITE_PASSWORD=yourpassword` to `.env`, or set it in the
  environment the app runs in, and restart the app.
- **Clear it**: Remove the variable or set it to an empty string, and restart
  the app. With `DEBUG` false, `manage.py check` and the container's startup
  output then show the warning `otzar.W001`, as a reminder that every page is
  open to anyone.

When the gate is on, a visitor who is not logged in sees a password prompt on
every page, including `/accounts/login/` and `/admin/login/`. A cataloger's
first visit is the gate, then the login page. The right password is recorded
in the visitor's session; logging out keeps it, so the gate does not reappear
after logout. Logged-in users pass the gate without it.

Three paths are exempt: `/health/` for the uptime check, `/robots.txt`, and
`/ingest/phone-auth/`, the URL in the QR code a phone scans. Every other ingest
page requires a login.

**Rotating the password.** Change `SITE_PASSWORD` and restart. Sessions that
passed the old password keep their access until the session expires
(`SESSION_COOKIE_AGE`, two weeks). `manage.py clearsessions` removes only
expired sessions. To end every session at once, which also logs every user out:

```bash
just manage shell -c \
  "from django.contrib.sessions.models import Session; Session.objects.all().delete()"
```

### The list of other spellings

A search finds other spellings of a word: those that differ only by letters
that sound alike, which it tells by a rule, and those in a list. The user guide
describes [both](user-guide.md#other-spellings). To change the list, log in at
`/admin/` and open **Other spellings**. A superuser can do this, and so can a
staff account that has been given the permissions for "group of spellings".

Each row is a group of spellings of one word. A search for any of them finds
all of them. A change holds from the next search on, and the search index does
not have to be rebuilt.

- **Find a group** by typing any spelling in it, or pick one kind, or the
  groups that are on or off, at the side.
- **Turn a group on or off** with the box in the **On** column, then press
  **Save** at the foot of the list. For several at once, tick the boxes at the
  start of their rows and choose **Turn on** or **Turn off** in the **Action**
  menu. A group that is off stays in the list and does nothing.
- **Add a group** with **Add group of spellings**. Type one spelling to a line,
  each a single word. The order makes no difference.
- **Change or delete a group** by opening it.

The form lists what the search joins by itself, which needs no line in a group.
If you type a spelling that adds nothing, the form names it after saving. It
also says when a spelling is in another group. That is allowed: a search for a
word that is in two groups finds both, and a search for another word in one of
them finds only that one. With Moshe in one group with Moyshe and in another
with Moses, Moshe finds all three, and Moses does not find Moyshe.

The list starts with spellings, which are on, and with English forms of first
names (Moshe, Moses), Passover, Messiah and a few last names (Cohen, Cohn),
which are off. These groups can be changed and deleted like any other. They are
added once, when the list is created, and an upgrade does not put back what was
changed or deleted.

### Shelves

The boxes that ask for a shelf offer every shelf the catalog has, so setting
the shelves up before cataloging keeps each one written one way. Log in at
`/admin/`, open **Shelves**, and choose **Add shelf**. **Save and add another**
goes straight on to the next.

The list shows how many records each shelf has. Changing a shelf's name changes
it on all of its records. A shelf that somebody typed by mistake stays in the
boxes until it is deleted: choose **No linked records** beside the list, and
delete it there.

One shelf may have been written several ways. To make them one, tick each of
them in the list, choose **Merge selected shelves into one** under **Action**,
and press **Run**. The next page asks which name to keep, or for a new one. The
books on all of them are then on that shelf, and the other names are gone.

### Phones signed in with the QR code

The code on the scanning pages holds a link that signs a phone in as the user
who is showing it. A link works once, within five minutes, and only while that
user stays logged in on the computer: logging out, or changing the password,
cancels it. The page draws a new code every two minutes.

The phone is signed in for 12 hours. During that time it can add and edit
records, but it cannot open the admin, delete records or show a code for
another phone, whatever the account can do elsewhere. Logging in on the phone
with a username and password removes these limits. To end a phone's session
sooner, log out on the phone, or change the account's password, which also logs
out the account's other sessions.

### Applying code updates

The deployed site is updated with `just deploy`, which puts a commit's image on
the instance; see [Deployment](deployment.md). The image's entrypoint runs
`manage.py migrate --noinput` and `manage.py reindex` before starting gunicorn,
so a deploy applies pending migrations and rebuilds the search index.

A local checkout is updated with:

```bash
git pull
uv sync
uv run python manage.py migrate
uv run python manage.py reindex
```

Restart the development server afterwards so it picks up the new code and any
changed environment variables.

Migrations are written to be non-destructive. Review each migration before
merging it.

### Loading test data

Populates the database with representative sample records for development or
demos:

```bash
uv run python manage.py load_test_data
# or:
just load-test-data
```

This creates sample authors, publishers, subjects, series, shelves, and
catalog records. It uses `get_or_create`, so running it again adds nothing
that is already there. With `--clear` it first deletes the whole catalog; see
[`load_test_data`](#load_test_data).


## Management commands

Each command below runs as `uv run python manage.py <command>` in a local
checkout, and as `just manage <command>` on the deployed site.

### `load_test_data`

Loads representative test data (authors, records, series, shelves) for
development and demos, then rebuilds the search index.

```bash
uv run python manage.py load_test_data [--clear]
```

| Option | Default | Description |
|---|---|---|
| `--clear` | off | Delete the whole catalog before loading: every record and everything attached to it, its title page photographs and cover included, and every author, publisher, subject, series and shelf. Accounts, scans and the list of other spellings are kept. This cannot be undone. |

Without `--clear` it uses `get_or_create`, so running it again does not
duplicate data.

### `reindex`

Rebuilds the full-text search index (`catalog_fts`) from the catalog records.

```bash
uv run python manage.py reindex
```

No arguments. It drops the index table, recreates it and fills it from
every record in one transaction, then reports how many records it
indexed. A record it cannot index is skipped and listed by record id
rather than aborting the rebuild.

The container runs it at every start. If it fails there, the app starts with
the index it had, and the log says "the search index was not rebuilt". Run it
by hand after restoring a database, or when search returns nothing for queries
that should match.

### `clean_control_characters`

Removes characters that display as nothing from text already stored. The
parser leaves them out of what it reads, so this repairs records added before
it did, or by another route.

```bash
uv run python manage.py clean_control_characters [--apply]
```

| Option | Default | Description |
|---|---|---|
| `--apply` | off | Write the repairs. Without it the command lists each field it would change, with the value before and after, and writes nothing. |

It removes:

1. The C1 control characters (U+0080 to U+009F) from every text field of a
   record, an author, a publisher and a subject. MARC brackets a leading
   article that sorting skips between two of them, U+0098 and U+009C.
2. The marks that steer text direction (U+061C, U+200E, U+200F, U+202A to
   U+202E and U+2066 to U+2069) from a record's title statement and
   description: the title, its romanization and subtitle, the part number and
   title, the statement of responsibility, the place, the publication
   statement, the edition and the extent. Notes, and what a person writes
   about their own copy, keep any they have.

With `--apply` it rebuilds the search index entry of every record it changed.

### `cleanup_staging`

Deletes old discarded scan results and orphaned staging images, and
finishes moving title page photographs to their records. It reports what it
would do and changes nothing unless `--apply` is passed, because none of these
deletions can be undone. On the deployed site a daily timer runs it with
`--apply`; see [Scheduled jobs](deployment.md#scheduled-jobs).

```bash
uv run python manage.py cleanup_staging [--days N] [--apply]
```

| Option | Default | Description |
|---|---|---|
| `--days` | `STAGING_RETENTION_DAYS` | Retention period in days, for this run in place of the setting. Discarded `ScanResult` records and orphaned staging images older than this are removed. |
| `--apply` | off | Delete. Without it the command writes nothing and pings nothing. |

This removes:
1. `ScanResult` objects with status `discarded` where `updated_at` is older
   than the cutoff, and the image file each one holds.
2. Files under `staging/` in the media storage (`MEDIA_ROOT/staging/`, or
   the media bucket's `staging/`) that no `ScanResult` references, whose
   modification time is older than the cutoff.

Adding a record from a title page scan saves the record first and then moves
the scan's photograph to it. When the request is cut off between the two, by a
deploy, a restart or a stopped worker, the confirmed scan keeps its photograph
under `staging/`. The sweep moves each such photograph to its record. When the
record has been deleted since, the photograph is deleted instead, as the
record's own photographs were, once the scan is older than the cutoff.

Scans awaiting OCR are left alone at any age. They are unfinished work
rather than rejected work, and nothing else in the application removes
them.

A file whose age cannot be read or that cannot be deleted is reported and
left for the next run, and the sweep goes on to the rest. Any such file, or a
sweep that cannot run at all, makes the command exit non-zero. With `--apply`
and `STAGING_SWEEP_PING_URL` set, it requests that URL after a clean sweep and
the URL with `/fail` appended, carrying the errors, after a failed one.

### `clean_headings_naming_nothing`

Takes out of records read from MARC what names nothing: a place or publisher
that the record says is not known ("[S.l.]", "[s.n.]", "[Verlag nicht
ermittelbar]"), a series title that is only a number ("#", "; 134"), a period
from a chain of subjects (":z Geschichte"), and a language that is not a code
("|||"). The parser leaves these out of a record it reads; this applies the
same rules to the records already in the catalog. It reports what it would
change and writes nothing unless `--apply` is passed.

```bash
uv run python manage.py clean_headings_naming_nothing [--apply]
```

| Option | Default | Description |
|---|---|---|
| `--apply` | off | Write the changes. Without it the command writes nothing. |

For each record that has its catalog's MARC, it reads the MARC again with the
parser, and:

1. takes off the record the publishers, series and subjects that name nothing,
   and its volume number in such a series;
2. replaces a place that names nothing with the place the parser reads, which
   is none unless the field gives another;
3. replaces a language that is not a code with the one the parser reads, from
   008 or 041, or with none;
4. where it changes the place or takes off a publisher, and the record has no
   publication statement, adds the one the parser reads, so that the record's
   page still says in the catalog's words that the place or publisher is not
   known;
5. clears the place of a publisher on those records where that place names
   nothing, since a record with no place of its own shows its publisher's.

It then reindexes the records it changed. A record with no MARC, entered by
hand or from Open Library, is left alone, and so is anything else in a record
that differs from its MARC. A value that names nothing only in part, such as a
place stored as "Dimashq : [S.l.]", is left as it is.

Headings that name nothing and have no records left are listed, not deleted.
To delete them, open the list in the admin, choose **No linked records**
beside it, select them and run **Delete selected items with no linked
records**.

### `snapshot_db`

Uploads a dated copy of the database to the backup bucket and test-restores
the Litestream replica. See [Backup and restore](#backup-and-restore).

```bash
uv run python manage.py snapshot_db [--replica-timeout SECONDS]
    [--restore-timeout SECONDS] [--no-ping]
```

| Option | Default | Description |
|---|---|---|
| `--replica-timeout` | 60 | Seconds to wait for Litestream to upload a write the command makes. |
| `--restore-timeout` | 300 | Seconds to allow the test restore. |
| `--no-ping` | off | Do not request `BACKUP_PING_URL`. For a run that is not the scheduled one, whose ping would hide that the schedule had stopped. |

Exits non-zero when the snapshot, the replica check or the success ping
fails.

### `check_replica`

Run by `entrypoint.sh` at every start, before it restores the database. It
compares `LITESTREAM_REPLICA_PATH` and the database on disk with the replicas
in the backup bucket, and exits non-zero, stopping the start, when the start
would serve or replicate the wrong data. See [Backup and
restore](#backup-and-restore).

### `fetch_snapshot`

Downloads a snapshot from the backup bucket and unpacks it to the database
path, or to `--output`. It refuses to write over an existing file.
`deploy/rebuild.sh --snapshot` runs it; it is rarely run by hand.

```bash
uv run python manage.py fetch_snapshot YYYY-MM-DD|YYYY-MM [--output PATH]
```

### `backup_status`

Prints the free space on the disk that holds the database, whether
`BACKUP_PING_URL` and `STAGING_SWEEP_PING_URL` are set (not the URLs
themselves), the newest object under the replica path with its age, and the
snapshot that `snapshots/latest.json` names, with its age and record count.
With `LITESTREAM_MODE` other than `replicate`, it says so in place of the
replica's age. `just backup-status` runs it on the deployed site.

```bash
uv run python manage.py backup_status
```

No arguments. It writes nothing, and exits non-zero only when
`AWS_S3_BACKUP_BUCKET` is unset or the bucket cannot be read. Litestream
uploads only when the database changes, so an old replica object on a day
with no cataloging is not a fault; `snapshot_db` is the test of replication.

### `enrich_authors`

Looks authors up in VIAF and records what it holds for each: the VIAF ID, when
the author has none, and the forms of the name that the author lacks. A
romanization of a name in another script goes in `name_romanized` when that is
empty, and the rest in `variant_names`. The records under an author who gains a
form are reindexed. Without `--author`, it looks up every author with no VIAF
ID, newest first.

```bash
uv run python manage.py enrich_authors [--dry-run] [--limit N]
    [--author ID]...
```

| Option | Default | Description |
|---|---|---|
| `--dry-run` | off | Print what VIAF returns and save nothing. VIAF is still asked. |
| `--limit` | no limit | Look up at most this many authors. |
| `--author` | every author with no VIAF ID | Look up the author with this id, whether it has a VIAF ID or not. Repeat it for several. An id that is no author's stops the command before any lookup. |

Without `--dry-run` it writes. Requests to VIAF are `SRU_REQUEST_DELAY`
apart, 3 seconds unless that is set, and the command prints how long the
waiting can add up to before it starts. An answer already in the response
cache is not asked for again.

### `fetch_covers`

Looks for a cover in the Open Library Covers API (`COVER_API_URL`) for each
record that has none and has at least one identifier, by its ISBN, then its
OCLC number, then its LCCN, waiting half a second before each record. A cover
found is stored as the record's `RecordCover`, under `covers/` in the media
storage. Adding a record from a search's candidate looks its cover up too;
this command is for the records left without one, such as those entered by
hand.

```bash
uv run python manage.py fetch_covers [--dry-run]
```

| Option | Default | Description |
|---|---|---|
| `--dry-run` | off | List the records it would look up, with their identifiers, and send no requests. |

Without `--dry-run` it writes each cover it finds.

### `clean_marc_punctuation`

Removes the punctuation MARC leaves at the end of a field (` :`, ` ;`, ` /`,
` =`, `,`, and a full stop that does not end an initial or an abbreviation)
from each record's title, romanized title, subtitle, place and date, from
the names and romanized names of authors and publishers, and from subject
headings. It prints each change.

```bash
uv run python manage.py clean_marc_punctuation [--dry-run]
```

| Option | Default | Description |
|---|---|---|
| `--dry-run` | off | Print what would change and save nothing. |

Without `--dry-run` it saves every change. It does not update the search
index; run `reindex` after it.

### `clean_control_characters`

Removes C1 control characters (U+0080 to U+009F) from the text fields of
records, authors, publishers and subjects. The ones found in catalog data
are U+0098 and U+009C, MARC's marks around a leading article that a sort
skips, which no browser displays. The MARC parser drops them; this command
repairs text stored with them. It prints each change.

```bash
uv run python manage.py clean_control_characters [--apply]
```

| Option | Default | Description |
|---|---|---|
| `--apply` | off | Save the changes, and reindex every record they reach, through its own text or its authors', publishers' or subjects'. Without it the command writes nothing. |


## Backup and restore

What is worth keeping:

- `DATA_DIR/db.sqlite3` -- the catalog database, including the full-text
  search index.
- Uploaded images -- in `DATA_DIR/media/`, or in the media bucket when
  `AWS_S3_MEDIA_BUCKET` is set.
- `DATA_DIR/cache/` -- the file-based cache of catalog responses. They are
  fetched again when needed; no need to back it up.
- `DATA_DIR/gate/` -- the site password gate's counts of wrong passwords, each
  kept for an hour; no need to back it up.

Static files are built into the container image and are not backed up either.

### Database backups in the container image

The image backs up the database by two mechanisms, both writing to the bucket
named by `AWS_S3_BACKUP_BUCKET`. Both work on any Docker host with a local
disk.

**Continuous replication, for losing the machine.** `entrypoint.sh` runs the
application under [Litestream](https://litestream.io), which copies every
change to `s3://<bucket>/<LITESTREAM_REPLICA_PATH>` within about a second.
Litestream writes a full snapshot of the database there once a day and keeps
seven days of history, so any moment in the last week can be restored. At
start, before migrations run, the entrypoint restores the latest replicated
copy if `DATA_DIR` holds no database; a new disk therefore starts from the
backup rather than empty. When nothing under `litestream/` in the bucket holds
an object, as on the very first start, migrations create an empty database.
The entrypoint refuses to start when `DATA_DIR` is unset or inside `/app`,
since a database there would be lost on the next deploy.

Before restoring, the entrypoint runs `manage.py check_replica`, which stops
the start in three cases, each of which would otherwise serve or replicate the
wrong data without any check failing:

- `LITESTREAM_REPLICA_PATH` names a path older than the newest under
  `litestream/`. Each rebuild moves replication to a new path,
  `litestream/db-<UTC timestamp>`, and records it only in the instance's
  `.env`, so an instance rebuilt after losing the machine starts with a `.env`
  naming `litestream/db`. The message names the path to set.
- `DATA_DIR` holds no database and there is nothing under the configured path
  to restore it from, while the bucket holds a replica elsewhere. Starting
  would serve an empty catalog.
- The database on disk is behind its replica, as after starting from an older
  copy of the disk, such as an EBS snapshot. Litestream would replicate
  the older state over the newer one. Run `just rebuild --latest`.

When the database is on disk but the check cannot tell (the bucket or
Litestream unreachable, no position recorded), it prints a warning and the
start goes ahead, so a passing fault does not keep the site down.

**Daily snapshots, for a mistake noticed later.** `manage.py snapshot_db`
copies the database with SQLite's online backup API, compresses it, and
uploads it:

| Key | Contents | Kept |
|---|---|---|
| `snapshots/YYYY/MM/DD/db.sqlite3.gz` | The database | 35 days |
| `snapshots/YYYY/MM/DD/manifest.json` | Record count, commit, time | 35 days |
| `monthly/YYYY/MM/` | A copy of the first pair taken that month | 400 days |
| `snapshots/latest.json` | The newest manifest | Replaced daily |

Dates in keys are UTC. The monthly copy is made from the month's first
snapshot, on whatever day it is taken, so a month whose 1st was missed still
gets one. The retention periods are the bucket's lifecycle rules, not the
command's. The host's scheduler runs the command daily, as
`docker compose exec app python manage.py snapshot_db`, and a deploy runs it
with `--no-ping` before replacing the image.

The same command tests the replica: it writes one row to the database, waits
for Litestream to upload a new object under the replica path, then restores
the replica to a scratch file beside the database and checks that the copy
holds that row and passes SQLite's integrity check. A replica that uploads but
no longer restores fails the day it breaks. It also fails when the disk that
holds the database has less than `DISK_FREE_MIN_MB` free. When the disk check,
the snapshot and the test all succeed it requests `BACKUP_PING_URL`; on any
failure it requests that URL with `/fail` appended, carrying every error, and
exits non-zero. The service behind the URL alerts when a day passes without a
success ping, which also covers a scheduler that has stopped running the
command.

### Rebuilding from a backup

`just rebuild`, run from the operator's machine, runs `deploy/rebuild.sh` on
the instance over SSH (the `DEPLOY_HOST` variable in the local `.env`) with
exactly one of:

| Option | Restores |
|---|---|
| `--latest` | The replica's current state |
| `--at TIME` | The replica's state at `TIME`, an RFC 3339 time such as `2026-09-22T14:00:00Z`, within the last seven days |
| `--snapshot YYYY-MM-DD` | The daily snapshot for that UTC date, within the last 35 days |
| `--snapshot YYYY-MM` | The monthly snapshot for that month, within the last 13 months |

`--latest` and `--at` also take `--from PATH` to restore from a replica path
other than the one in use.

The script stops the app; moves the database, its `-wal` and `-shm` files and
Litestream's state directory to `DATA_DIR/pre-rebuild/<timestamp>/`;
restores; sets `LITESTREAM_REPLICA_PATH` in the instance's `.env` to a new
path, `litestream/db-<UTC timestamp>`; starts the app; and prints the record
count, the newest record's creation time and the replica path in use. If the
restore fails, the app is left stopped, `.env` is left unchanged, and the
script says where the previous database is.

Replication resumes into the new path because resuming into the old one would
write the restored, older database over the history that followed it, which
is the history needed if the chosen point turns out to be wrong. The old path
stays in the backup bucket, and `--from <old path>` restores from it, until it
is removed by hand: no lifecycle rule covers `litestream/`, and Litestream
prunes only the path it is replicating to. `rebuild` prints the old path. Once
the rebuilt site is known to be right, remove it with an administrator's AWS
identity:

```bash
aws s3 rm --recursive s3://<backup bucket>/<old path>/
```

Images are not rolled back with the database. They stay in the media bucket,
so a restored record points at an image that still exists. The exception is a
record that had been deleted: its cover and its photographs were deleted with
it, and for 30 days each can be brought back as described below.

### Backing up a local database

SQLite runs in WAL mode, so copying `db.sqlite3` while the app is writing can
capture an inconsistent file. Use the SQLite backup command, which is safe
against a live database:

```bash
sqlite3 "$DATA_DIR/db.sqlite3" ".backup /path/to/backup.sqlite3"
```

The alternative is to stop the app first and copy `db.sqlite3` along with any
`db.sqlite3-wal` and `db.sqlite3-shm` files beside it.

On the filesystem, media files are ordinary files. Copy `media/` with `rsync`
or an equivalent tool.

In the media bucket, the backup is the bucket's versioning: an overwritten or
deleted image stays as a noncurrent version for 30 days. Recovering one means
restoring that version with an administrator's AWS identity, since the key the
app runs with cannot read old versions:

```bash
aws s3api list-object-versions --bucket <bucket> --prefix <image key>
aws s3api copy-object --bucket <bucket> --key <image key> \
    --copy-source "<bucket>/<image key>?versionId=<version id>"
```

Restoring the database does not require restoring the bucket: the records
point at object keys, and the objects stay where they are.

### Restoring a local database

A deployment restores with `just rebuild`, above. For a database kept outside
the container image:

1. Stop the app.
2. Put the database file back at `DATA_DIR/db.sqlite3`, deleting any stale
   `db.sqlite3-wal` and `db.sqlite3-shm` files next to it.
3. Restore `media/`, if media is on the filesystem.
4. Start the app.

The FTS index (`catalog_fts`) is a table in the same database file, so it comes
back with the restore. If search returns nothing after a restore, rebuild it:

```bash
uv run python manage.py reindex
```

Check a restore by comparing the record count against what the source held,
opening a known record, and running a search that should return hits.


## Monitoring

### Health check

The app exposes a health check at `/health/`. It runs `SELECT 1` against the
database and returns:

- `200 {"status": "ok"}` when healthy.
- `503 {"status": "error"}` when the database is unreachable. The error
  itself goes to the log, since it can name database files and settings.

The site password gate exempts the endpoint, so it answers without
authentication.

### Logs

Gunicorn writes access and error logs to stdout and stderr
(`--access-logfile -` and `--error-logfile -` in `entrypoint.sh`), where the
process manager or container runtime collects them. The application writes
its own log lines, and the traceback of any request that fails with a server
error, to the same stream with a timestamp, level and logger name.


## Troubleshooting

### Search returns nothing

Search reads the `catalog_fts` index rather than the record table, so
an empty index and an empty catalog look the same from the search
page.

Check whether the catalog holds records and the index does not:

```bash
uv run python manage.py shell -c "from catalog.models import Record; from django.db import connection; c = connection.cursor(); c.execute('select count(*) from catalog_fts'); print(Record.objects.count(), c.fetchone()[0])"
```

If the record count is non-zero and the index count is zero, run
`uv run python manage.py reindex`. Check the application logs for
`Could not index record` warnings, which name records the rebuild had
to skip.

### Database locked errors

SQLite is configured with WAL mode and a 5-second busy timeout
(`PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;`). A transaction takes the
write lock when it starts (`transaction_mode` in `otzar/settings.py`), so two
that overlap wait for each other instead of failing. Under normal use (2-3
concurrent catalogers), this is sufficient.

If "database is locked" errors appear:

- Check the application logs for concurrent write contention.
- Ensure only one instance of the app writes to the database. SQLite does not
  support multiple writers across machines.
- As a last resort, restart the app.

### Migration failures

If `migrate` fails:

- Check the logs for the specific error.
- Inspect the database directly with `uv run python manage.py dbshell`.
- If the migration is reversible, run
  `uv run python manage.py migrate <app> <previous_migration>` to roll back.
- If data is corrupted, restore from backup.

### API key issues (Anthropic)

When a title page cannot be read for a reason that has nothing to do with the
photograph, the page says so:

- **"Title pages cannot be read..."**: the API refused the key, the account or
  the model. Verify `ANTHROPIC_API_KEY` is set in the environment the app runs
  in, that the key has not been revoked, that the account has credit, and that
  `CLAUDE_MODEL` is a valid model name.
- **"The reading service did not answer..."**: the API was busy, could not be
  reached, or took more than 80 seconds. The app does not try again by itself.
- **"The reading service refused this request..."** for every photograph: the
  request itself was refused, which is also what a spend limit reached looks
  like. Check the workspace's spend limit, and that the model in
  `CLAUDE_MODEL` takes the effort in `OCR_EFFORT`; for one that takes none,
  set `OCR_EFFORT=none`.

The log has the API's own message, after "The Anthropic API gave no answer".

ISBN barcode scanning and manual entry do not require an API key.

### SRU endpoint failures

External catalog lookups may fail if upstream services are down or have changed
their URLs. The results and the review queue then say "Could not search", with
the name of the catalog. A failed lookup is not cached, so "Search again" in
the review queue asks the catalog again.

A catalog that could not be reached is not asked again for five minutes, except
by "Search again". The log says so, in a line that begins "Not asking" and
gives the catalog's code. Meanwhile the results say "not asked" after the
catalog's name, and the lookups do not wait for it.

- Check the logs for lines that begin "No answer to". Each gives the query and
  the reason: a connection that failed or took more than 5 seconds, a timeout,
  an HTTP status, or the catalog's own error message. For Open Library the line
  begins "No answer to Open Library" and gives the ISBN.
- Test the endpoint directly:
  `curl "https://nli.alma.exlibrisgroup.com/view/sru/972NNL_INST?version=1.2&operation=searchRetrieve&query=alma.isbn=0123456789"`
- If an endpoint URL has changed, update the corresponding `SRU_*_URL`
  variable.

### Static files not loading

Static files are served by WhiteNoise and collected by `collectstatic`. If
styles or scripts are missing:

- The Tailwind build step in the Dockerfile may have failed. It runs
  before `collectstatic` and generates `static/css/tailwind.css`, which
  is not in the repository. Check the build logs.
- The `collectstatic` step in the Dockerfile may have failed. Check the build
  logs.
- Verify `STATIC_ROOT` points to `staticfiles/` in the project directory.

### Site password not working

`SITE_PASSWORD` is read at startup. Changing the variable requires a restart
to take effect. Clearing it disables the gate entirely; with `DEBUG` false,
`manage.py check --deploy` then reports `otzar.W001`.

A visitor who already entered the old password keeps access after a change;
see "Rotating the password" under [Setting or clearing the site-wide
password](#setting-or-clearing-the-site-wide-password) to end those sessions.
