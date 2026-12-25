# Developer Documentation

## Getting started

1. Clone the repository and `cd` into it.

2. Install [uv](https://docs.astral.sh/uv/) if you don't have it already.

3. Install dependencies:

    ```bash
    uv sync
    ```

4. Copy the example environment file and configure it:

    ```bash
    cp .env.example .env
    ```

    The copy sets `DEBUG=true`, which local development needs. Absent or
    false, the settings run as production does: error pages show nothing
    of the settings, cookies are sent only over HTTPS, and the app
    refuses to start on the fallback `SECRET_KEY`. The settings read only
    this `.env`, the one beside `manage.py`; a checkout inside another
    one, such as a git worktree, needs a copy of its own.

    At minimum, set `SECRET_KEY`. Generate one with:

    ```bash
    uv run python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
    ```

    Set `ANTHROPIC_API_KEY` if you need title page OCR. The SRU endpoint URLs
    have sensible defaults and can be left blank for local development.

5. Run migrations and create an admin user:

    ```bash
    uv run python manage.py migrate
    uv run python manage.py createsuperuser
    ```

6. Start the development server:

    ```bash
    just dev
    ```

    The site is available at `http://localhost:8000`. The Django admin is at
    `/admin/`.

    `just dev` builds the stylesheet before it starts the server, so a
    fresh clone renders styled without a separate step. The first build
    downloads the Tailwind CLI (about 80 MB) into
    `.django_tailwind_cli/` and takes a few seconds; later builds take
    about a second.

## Styling

Tailwind compiles `static/css/tailwind.css` from `assets/input.css`
by scanning the four template directories named with `@source`. The
compiled file is generated, not committed: `.gitignore` excludes it.

Build it with:

```bash
just tailwind
```

Two consequences worth knowing:

- **A checkout has no stylesheet until something builds one.**
  `just dev`, `just lan`, `just test`, `just test-e2e` and
  `./scripts/check.sh` all build it first, and so do both test jobs in
  CI and the container image. Running `uv run pytest tests/e2e/`
  directly does not, and `tests/e2e/test_stylesheet.py` fails with an
  explicit message when the file is absent, rather than letting the
  rest of the suite pass against an unstyled page.
- **The build is always forced.** `manage.py tailwind build` on its own
  rebuilds only when `input.css` is newer than the output, which misses
  the case that matters: a template adds a class and the compiled file
  never learns about it. Every place that runs the build passes
  `--force`.

`templates/base.html` links the stylesheet through `versioned_static`,
which appends the file's modification time as a `?v=` query string. A
rebuild changes the timestamp and so changes the URL, which is what
gets a browser -- and the phone used for scanning -- to fetch new CSS
instead of reusing what it has. When the file is missing the tag falls
back to the unstamped URL rather than raising, so a bare `href` with no
`?v=` means nothing built the stylesheet.

## Project structure

The project has three Django apps plus the `otzar` project package.

### `catalog`

The core app. Holds all bibliographic models (`Record`, `Author`,
`Contribution`, `Subject`, `Publisher`, `Series`, `SeriesVolume`, `Location`,
`ExternalIdentifier`, `OtherSource`, `TitlePageImage`, `RecordCover`), the
list of other spellings (`SpellingGroup`), the row `snapshot_db` writes to
test replication (`ReplicationProbe`), full-text search (FTS5), browse views,
and record detail/edit views.

Key files:

- `catalog/models.py` -- all catalog data models
- `catalog/letters.py` -- what counts as a letter when text is compared
- `catalog/sounds.py` -- the rule for spellings that sound the same
- `catalog/spellings.py` -- the other spellings that are listed
- `catalog/search.py` -- FTS5 virtual table management and search functions
- `catalog/nearby.py` -- the nearest words, for a search that finds nothing
- `catalog/results.py` -- search results, filters and the order they are in
- `catalog/browse.py`, `catalog/filing.py` -- the browse lists and their order
- `catalog/sets.py` -- the volumes of a set, and which are missing
- `catalog/language_codes.py` -- the name of a language from its MARC code, and
  the tag that marks text in it
- `catalog/image_files.py` -- deletes an image's file when its row is deleted
- `catalog/id_generation.py` -- record ID generation logic
- `catalog/urls.py`, `catalog/search_urls.py`, `catalog/browse_urls.py` -- URL
  routing

### `sources`

External catalog integration. Contains clients for SRU-based library catalogs
and VIAF authority lookups, MARC record parsing, and the search cascade engine.

Key files:

- `sources/catalogs.py` -- the table of catalogs, and how each is asked
- `sources/sru.py` -- SRU client
- `sources/cache.py` -- cache of SRU responses
- `sources/viaf.py` -- VIAF authority search and enrichment
- `sources/marc.py` -- MARCXML parsing into structured bibliographic dicts
- `sources/cascade.py` -- search cascade engine and ISBN lookup

### `ingest`

Handles data input workflows: title page OCR, scan staging/review, and the
pipeline from raw input to catalog records.

Key files:

- `ingest/ocr.py` -- Title page OCR for metadata extraction
- `ingest/candidates.py` -- what a candidate would be in this catalog: the
  unsaved `Record`, its numbers, and the records already here under them
- `ingest/comparison.py` -- which candidates may be one book, and the facts on
  which they disagree
- `ingest/cards.py` -- lays candidates out as the cards a person chooses from
- `ingest/filling.py` -- what a chosen candidate leaves out that other
  catalogs' candidates for the same book give
- `ingest/photographs.py` -- checks an uploaded photograph before it is stored
- `ingest/phone.py` -- the session of a phone signed in with the QR code
- `ingest/models.py` -- `ScanResult`, `APIUsageLog`, `HandEntry` and
  `PhoneLink` models
- `ingest/urls.py` -- ingest workflow URL routing

### `otzar` (project package)

- `otzar/settings.py` -- Django settings, loaded from `.env` via python-dotenv
- `otzar/urls.py` -- top-level URL configuration
- `otzar/middleware.py` -- site password middleware, and the
  Permissions-Policy header
- `otzar/staff.py` -- who may use the admin and delete records: staff, but not
  on a phone signed in with the QR code. Use `staff_session_required` for a
  view and `staff_session` in a template rather than `is_staff`

## Architecture overview

Data flows through the system in this sequence:

1. **Input** -- A user provides bibliographic data in one of three ways: manual
   entry, ISBN/barcode scan, or title page image upload.

2. **OCR (if image)** -- The `ingest/ocr.py` module sends the image to Claude
   Vision, which returns structured metadata (title, author, publisher, place,
   edition, date) as JSON. The date is as printed: `sources/normalize.py` turns
   a Hebrew year into the two Gregorian ones it covers. This metadata feeds into
   the next step.

3. **External catalog search** -- The `sources/cascade.py` module takes
   metadata (from OCR, ISBN, or manual input) and queries external catalogs.
   For ISBN lookups, it queries NLI, LC and DNB directly, and three more
   catalogs when those have nothing. For metadata-based searches, it runs a
   cascade of progressively broader CQL queries against NLI and LC, stopping
   at the first one that returns results. What each catalog is asked is in
   `sources/catalogs.py`.

4. **MARC parsing** -- SRU responses contain MARCXML records. `sources/marc.py`
   extracts them from the SRU envelope using `mrrc` (a MARC record library),
   then parses standard fields (245 for title, 100 for author, 260/264 for
   publication info, 650 for subjects, etc.). It handles both the NLI pattern
   (Hebrew in primary fields) and the LC pattern (Hebrew in linked 880 fields).
   A record that cannot be read, or that has no title statement (245), is
   left out of what a search found, and so is an Open Library edition with no
   title.

5. **Candidate review** -- Parsed records from catalog searches are stored as
   candidates on a `ScanResult`. `ingest/cards.py` sets each out with the code
   that sets out a record's page (`catalog/record_page.py`), so a card shows
   what adding it makes. Candidates that share an ISBN, or a title and a year,
   are grouped, and the facts they disagree on are marked. A card's notes and
   MARC load when they are opened. The review queue and the barcode page lay
   out only the scan whose row is open, since comparing a scan's candidates
   grows with the square of their number; another row fetches its cards from
   `scan_records` when it is opened. The user chooses one and adds it on a page
   of its own (`confirm_candidate`). The links to that page carry the list they
   are in as `from`, and adding or discarding leads back there. That page
   offers the other candidates for the book as ones to include: each ticked one
   fills what the chosen one leaves out and replaces nothing
   (`ingest/filling.py`).

6. **Record creation** -- The selected candidate becomes a `Record` in the
   catalog, with related `Author`, `Subject`, `Publisher`,
   `ExternalIdentifier`, and other entities created as needed. Each included
   candidate is kept as an `OtherSource`. The record is indexed for full-text
   search.

7. **VIAF enrichment** -- Author records can be enriched via `sources/viaf.py`,
   which searches the Virtual International Authority File to resolve VIAF IDs,
   variant name forms, and linked source IDs (NLI/J9U, LC).

## Data model

All models live in `catalog/models.py` except `ScanResult`, `APIUsageLog`,
`HandEntry` and `PhoneLink`, which are in `ingest/models.py`.

### Record

The central model. Holds a unique `record_id` (auto-generated with a
configurable prefix), title (with optional romanized form), subtitle,
publication date (both integer for sorting and display string), place of
publication, language, source catalog (a code from `sources/catalogs.py`, such
as NLI), and the original MARC data as JSON in `source_marc`. Linked to a
creating user. Has M2M relationships to Author (through `Contribution`),
Subject, Publisher, Location and Series.

### OtherSource

Another catalog's record for the same book, included when the `Record` was
made. Holds the catalog, its MARC as JSON, and in `gave` the values taken from
it, by detail. `catalog/credits.py` compares those with what the record has, so
a value that a person has since rewritten is not credited to the catalog.

### Author

Name and optional romanized name. Stores a `viaf_id` for authority linking and
`variant_names` (JSON list) for alternate forms.

### Contribution

One author's part in one record, and the join between them: `roles` lists
MARC relator codes (`edt`), or the catalog's own word for a role that has no
code. One per author and record, in the order they were added, which for an
imported record is the catalog's.

### Subject

A subject heading with optional romanized form and source indicator (LC, NLI,
or local).

### Publisher

Name, optional romanized name, and place.

### Series and SeriesVolume

`Series` represents a named series with optional publisher link and total
volume count. `SeriesVolume` is a join model linking a Series to a Record with
a volume number and a `held` flag (whether the volume is in the collection).
`Series.kind` says whether a series is a set, which has a page of its own at
`/browse/series/<id>/`, or a publisher's series, which opens as its records.

### Location

A simple label for physical shelf/location within the collection. M2M with
Record.

### ExternalIdentifier

Links a Record to external identifiers: ISBN, LCCN, LC classification
(`LCC`), Dewey decimal classification (`DDC`), VIAF ID, OCLC number, and a
source's own control number, typed by the source's code. The sources whose
numbers are kept are `OWN_NUMBERS` in `sources/catalogs.py`: every catalog but
LC, whose number is the LCCN, and Open Library. Compound unique constraint on
(record, type, value). An OCLC number is kept as WorldCat writes it, the
digits alone: the prefixes a catalog writes before it in 035 `$a`, `(OCoLC)`,
`ocm`, `ocn` and `on`, are dropped, and so are the zeros an `ocm` number is
padded with.

### TitlePageImage

An uploaded image of a book's title page, linked to a Record and deleted with
it. Has a `staged` flag for images not yet associated with a confirmed record.
Images are stored under `title-pages/` in the media storage: `DATA_DIR/media/`
locally, or the media bucket when one is configured.

### RecordCover

A record's cover image, fetched from Open Library's Covers API, at most one
per record. Stored under `covers/` in the media storage, with the address it
came from in `source_url`, and deleted with its record.

### SpellingGroup

Spellings of one word, one to a line, that a search joins. `is_on` says whether
the search uses the group. `kind` (spelling, translation or last name) and
`note` are for whoever edits the list in the admin. A data migration adds the
first groups.

### ReplicationProbe

One row, holding only the time it was written, that `snapshot_db` rewrites to
test replication: Litestream uploads only when the database changes, so the
command makes a change and waits for it to reach the replica.

### ScanResult (ingest app)

A pending ingest workflow item. Tracks the scan type (ISBN or OCR), status
(awaiting_ocr while a title page is unread, then pending/confirmed/discarded),
the ISBN or uploaded image, raw OCR output, candidate records from catalog
search, the codes of the catalogs the last search could not reach
(`unanswered`) and of those among them it did not ask (`not_asked`), which
candidate was selected, and the final created Record. Linked to the scanning
user. A user has at most one pending ISBN scan for an ISBN, in either of its
forms: the lookup view leads a second send to the one waiting.

### APIUsageLog (ingest app)

One row per API call that was or may have been charged for: user, model, token
counts, and whether it produced a reading. `reserve()` writes the row before
the call, so the daily cap counts calls that are under way, and the row is
deleted if the call was refused or never connected. A row without a model is a
call that was sent and got no answer, because it timed out or its connection
was lost; it may have been charged for.

### HandEntry (ingest app)

The record a manual entry form added, by the token the form carried. Each empty
form gets a new token in a hidden field. A second post with the same token,
from a second press or Back and send again, is led to the record instead of
making another. The view looks the token up and saves the record in one
transaction, which takes the write lock at its start, so of two posts arriving
together the second finds the first's record. Deleted with its record.

### PhoneLink (ingest app)

A link that signs a phone in, shown as a QR code. Holds a random token, the
user, the screen to open, and the session that made it. `take()` deletes the
row to use the link up, and refuses a link whose session is no longer logged
in.

## External source integration

### The catalogs

`sources/catalogs.py` holds one `Catalog` entry for each library's catalog,
with everything that differs from one to the next: its address, SRU version
and record format, its ISBN index, and the steps of its title search. The
search, the choices on the models and the names on the pages all read it.

| Code | Catalog | Title page | ISBN |
|---|---|---|---|
| `NLI` | National Library of Israel | yes | first |
| `LC` | Library of Congress | yes | first |
| `DNB` | Deutsche Nationalbibliothek | no | first |
| `K10PLUS` | K10plus union catalog | no | last resort |
| `PENN` | University of Pennsylvania Libraries | no | last resort |
| `UMN` | University of Minnesota Libraries | no | last resort |

A catalog marked `last_resort` is asked for an ISBN only when none of the
others has it. To add a catalog that answers SRU with MARC 21, add its entry;
no migration is needed. A code is stored with every record that came from the
catalog, so it does not change.

`in_use()` is the one place that says which catalogs are asked.

`OPEN_LIBRARY`, in the same file, is a `Source`: the part of an entry that is
not about SRU, which is its code (`OPENLIB`), its name and its short label.
`Catalog` adds the rest. `SOURCES` is the catalogs and Open Library, and gives
the choices for `Record.source_catalog` and the numbers kept as a source's
own. `named()` gives a source as a sentence names it: "the Library of
Congress", "Open Library". The credit line, the list of catalogs that could
not be searched, and the cards read it.

### Open Library

`sources/openlibrary.py` asks Open Library for an ISBN. `look_up()` makes two
requests. The books API
(`/api/books?bibkeys=ISBN:<isbn>&format=json&jscmd=data`) answers `{}` for an
ISBN it does not have; for one it has, it gives the edition's key and its
authors' names. The edition's own record (`/books/<key>.json`) gives the rest,
the languages and the series included, which the books API leaves out. Its
authors are only keys there, each a request of its own to name.

`read_edition()` turns the two into the dict `parse_record()` makes of a MARC
record, with the same keys. It reads the title and subtitle, `by_statement`,
`edition_name`, the authors' names, `publishers`, `publish_places`,
`publish_date`, `pagination` or else `number_of_pages`, the first of
`languages` (a key ending in the MARC language code), the first of `series`,
`isbn_13`, `isbn_10`, and the first of `lccn`, `oclc_numbers`,
`lc_classifications` and `dewey_decimal_class`. Everything else is left out,
its subjects included: they are free text, not headings from a list of
subjects. The record has no `source_marc`.
Three keys carry what a catalog's record keeps in its MARC: `control_number`,
the edition's key (`OL22378020M`), kept as the record's Open Library number
as 001 is kept; and `year` and `year_precision`, which `publication_year()`
reads from `publish_date` as 008 Date 1 is read. A date is free text, so a
year is its one four-digit number. A date with two years in it gives none; a
decade or a century written as a catalog writes one, "199-" or "19--", gives
that, with the precision to match.

A card for an edition from Open Library says "not a library catalog's record"
after the name, and has no MARC to open (`Card.from_a_catalog`). The record
added from it says "Record from Open Library". It can fill what a catalog's
record leaves out, and the reverse, as any other record for the book can; the
`OtherSource` kept for it has no MARC.

Each request sends a User-Agent naming the application, with
`OPEN_LIBRARY_CONTACT` in parentheses when it is set, as Open Library asks.
Requests are a second apart within a worker process (`REQUEST_DELAY`), and
wait as long as the SRU client's to connect and to be answered. An answer is
cached as an SRU answer is: an edition for 30 days, and `{}` for one day. A
failed request, and an answer that is not a JSON object, are not kept.

### SRU client

`sources/sru.py` provides `SRUClient`, a dataclass-based HTTP client for SRU
(Search/Retrieve via URL) endpoints. It uses `httpx` for requests, and keeps
those to one catalog a second apart (`SRU_REQUEST_DELAY`) to be polite to
external servers. Each worker process keeps that delay for itself, so two
processes asking one catalog at once can send two requests in that second.
Different catalogs are asked at the same time, by `_at_once()` in
`sources/cascade.py`.

A request waits 5 seconds to connect (`CONNECT_TIMEOUT`) and 30 for the answer
(`REQUEST_TIMEOUT`). A catalog that is down does not connect, so it fails after
5 seconds rather than 30.

`client_for()` gives the client for a catalog in the table. `SRU_<code>_URL`
in the environment, such as `SRU_NLI_URL`, stands in for its address.
`SRU_VIAF_URL` does the same for VIAF.

`cql_value()` turns a value into a quoted CQL string. Every value that goes
into a query passes through it. The characters CQL treats specially (`"`,
`\`, `*`, `?` and `^`) become spaces: VIAF does not accept a backslash
escape, and NLI refuses a word that ends in an escaped quotation mark.

`SRUClient.search()` returns an `SRUResult` and does not raise for a failed
request. The catalogs report a query error with HTTP status 200 and a
diagnostic in the response, so `read_answer()` reads each response before it
counts as a success:

- `success` is true when the response is an SRU response with a record count,
  zero included.
- `refused` is true when the catalog was reached and sent a diagnostic in
  place of results. Another query to it may still be answered.
- Anything else, such as a timeout or a web page, is a failure with neither
  set.

### VIAF client

`sources/viaf.py` provides `VIAFClient` for authority lookups.
`search_by_author()` runs a cascade of query strategies: exact Hebrew heading,
romanized name, broad keyword, and multi-word AND queries. Results are parsed
into `VIAFCluster` objects containing VIAF IDs, main headings, source IDs, and
variant name forms.

`viaf_enrich()` scores clusters by the presence of NLI (J9U) and LC source IDs
and whether the query name appears in headings, returning the best match above
a minimum threshold.

### Search cascade

`title_search()` in `sources/cascade.py` asks every catalog that has
`title_steps`. Those steps are CQL queries, the narrowest first. NLI has 7,
from title, publisher and date to the title alone. LC has 4: the romanized
title with the date, the title with the date, then each title alone.

`run_cascade()` iterates through steps, formats CQL templates with available
metadata, skips steps where required fields are missing, and stops at the first
step that returns parsed MARC records. It goes on after a query the catalog
refuses and stops when the catalog cannot be reached. The `CascadeResult` has
`error` set when no step found a record and at least one query failed.

A publisher is asked for by the words that catalogs agree on
(`publisher_words()`), and a Hebrew year as either of two Gregorian ones. NLI
refuses a query that goes on after two years, so a date is last in its
template. For a volume of the Talmud, a catalog with `set_steps`, which NLI
has, is also searched for its set by title and publisher, unless the title
steps stopped because the catalog could not be reached (`unreachable`). A set
search that finds records is listed in the result's `also`, and its records are
added to the result's. The result keeps an `error` only when neither search
found a record.

A query asks for 50 records, in whatever order the catalog has them.
`rank_candidates()` in `sources/score.py` then orders them by how well they
agree with the title page, and the view keeps the first 20. A title counts as
the one on the page when the words they share come first in both; words that
follow do not matter. That puts a book before the books about it.

The LC server reads ASCII only. A query in Hebrew script returns unrelated
records, and a letter with a diacritic matches nothing. Its entry is marked
`latin_only`, so each title is sent in plain Latin letters ("hakshev" for
"Haḳshev"), and one with letters of another script is left out. A Hebrew book
is found there by its romanized title.

### Response caching

`sources/cache.py` keeps SRU, VIAF and Open Library responses in Django's
file-based cache (configured in settings, stored at `DATA_DIR/cache`). A
response with records is kept for 30 days, and one that reports zero records
for one day. A failed request, a response that is not SRU, and one with a
diagnostic are not kept.

### ISBN lookup

`isbn_lookup()` in `sources/cascade.py` queries NLI, LC and DNB at the same
time, each by the `isbn_index` in its entry. When none of them has the book, it
queries the catalogs of last resort, and when none of those has it either, Open
Library, through `_at_once()` as well. It returns a `CascadeResult` for each
catalog asked, keyed by its code, Open Library's under `OPENLIB`, so that one
catalog failing does not lose what the others found. A catalog that could not
be searched does not count as having the book, so Open Library is asked then
too.

The view removes hyphens and spaces from the number, and rejects one with the
wrong length or check digit, before it calls `isbn_lookup()`. It does not call
it for an ISBN already waiting in the sender's queue: the answer is the scan
waiting there. It looks again in the transaction that saves a new scan, in case
the same ISBN was sent from another screen while the catalogs were asked.

### Catalogs that could not be searched

A catalog's records are kept whenever it returned any. After either kind of
search, `ScanResult.unanswered` holds the codes of the catalogs that returned
none and whose result has an `error`. The search results, the incoming scans
list, the phone page and the review queue name them, and the line for each in
the search's progress says "no answer". When a search is repeated, a catalog
listed there keeps the candidates it gave that scan before.

A catalog that did not answer is not asked again for five minutes, except by
Search again. `_at_once()` in `sources/cascade.py` keeps the code of each
catalog whose result is `unreachable` in the default cache for
`NOT_ASKED_FOR` seconds, so every worker process sees it, and logs "Not asking
... except to search again". A result is `unreachable` after a timeout, a
failed connection, an HTTP error, a response that is not SRU, or an exception
while asking; a query the catalog refused does not count. Open Library's is
`unreachable` when either of its requests fails or its answer is not a JSON
object, and the same rule then applies to it. While the code is
kept, a search does not ask that catalog: its result is given at once, with
`not_asked` and `unreachable` set and an `error`. The progress line says "not
asked, because it did not answer in the last five minutes", the scan lists the
code in `not_asked` as well as `unanswered`, and the results and the queue put
the same words in parentheses after the catalog's name.

A row's **Search again** sends `from`, the list the row is in, and the view
passes `again=True` to `isbn_lookup()` or `title_search()`. Every catalog is
then asked. The result of each catalog asked, by any search, replaces what is
kept: `unreachable` keeps the code for another `NOT_ASKED_FOR` seconds, and
anything else removes it.

### Progress while a search runs

`isbn_lookup()` and `title_search()` take a `progress` callable. It is called
with each catalog as the search asks it, with no answer, and again with the
catalog's `CascadeResult` when it answers. A catalog that is not asked is
reported once, with its result. The catalogs of last resort, and Open
Library, are reported only when they are asked. An exception raised by
`progress` is logged and does not stop the search.

The search stays inside the request that starts it. A form marked
`data-search-progress` sends a token it makes up, and `ingest/progress.py`
records each catalog's line under the user and that token in the default
cache, which the worker processes share. `static/js/search-progress.js` asks
`/ingest/search-progress/` for the lines once a second while the form waits,
and stops when the answer arrives or after five minutes. The list drawn with
the page, from the `catalogs_asked` tag, names the catalogs asked first.

## OCR integration

`ingest/ocr.py` processes title page images using the Anthropic Messages API
with image input.

The prompt instructs the model to:

- Read all Hebrew text on the page
- Extract 9 fields, `OCR_FIELDS`: title, subtitle, publisher, place, date,
  title_romanized, author, author_romanized, edition
- Give the date as printed: a Hebrew year copied letter by letter, not
  converted, and a Gregorian year only where the page prints one
- Transliterate using ALA-LC Hebrew romanization rules
- Return plain Hebrew (no nikkud/vowel points)
- Use null for unreadable fields

The request carries a JSON schema for the nine fields, so the reply is valid
JSON with every key present and needs no repair before it is parsed. A reply
with every field null is a reading of a page nothing could be taken from. A
refusal, a reply cut short and one that broke the schema return no reading,
with the tokens they used. The answer is read from the reply's last text block,
and only when the model ended its turn: a model that thinks sends its thinking
first.

When the API gives no reply at all, `extract_metadata_from_image` raises
`OCRUnavailable`, whose message is shown to the user and says whether the
site's access, the request or the service was at fault. A call is made once,
without retries, and waits at most `OCR_TIMEOUT`, which must stay shorter than
the lease `run_ocr` takes on the scan (`OCR_LEASE_TIMEOUT`): after that,
another device may start a call of its own.

`ingest/photographs.py` decodes an upload before it is stored. It accepts a
JPEG within the API's limits (7.5 MB, 8000 pixels on a side) and names the
stored file itself, since S3 serves a file as the type its name had when it was
stored.

The model is configurable via `CLAUDE_MODEL` (default: `claude-sonnet-5-6`),
and how much it thinks before it answers via `OCR_EFFORT` (default: `medium`).
`OCR_EFFORT=none` sends no effort, for a model that takes none.

Requires `ANTHROPIC_API_KEY` in the environment.

## Search

### What counts as a letter

`catalog/letters.py` has the one rule for reading text that is compared with
other text. Search, the order of the browse lists (`catalog/filing.py`), the
browse lists' find box and the record form's suggestions
(`ingest/suggestions.py`) all use it.

- `words()` folds case and drops accents, vowel points, the signs for alef and
  ayin, and quotation marks and apostrophes inside a word. Other punctuation
  separates words.
- A hyphen, maqaf or full stop between two letters ties them. `words()` takes
  tied words separately, `closed_up()` takes them as one, and `pieces()` keeps
  them together in a list.
- `as_written()` gives the same words with their capitals, accents and marks.

### Other spellings

`catalog/sounds.py` has the one rule for spellings that sound the same. `key()`
turns a word into a key that all of them share, so Chaim, Ḥayim, Haim and
Hayyim have one key. It covers words of four Latin letters or more, and doubled
vav and yod in Hebrew. A word without a key stands for itself, with a 0 in
front. The rule covers only differences that do not also join different words
often. A difference of vowel, or of s for t, is left to the list.

`catalog/spellings.py` reads that list, the `SpellingGroup` rows that are on,
at each search. Nothing of it is in the index, so changing it needs no
`reindex`. A word is searched by the other words in its own groups and by what
the rule joins to those, and groups that share a word are not merged.

The browse lists' find box and the record form's suggestions use the rule and
not the list. In the form, a name that only sounds the same is offered last and
does not count as the name typed, so that one can still be added.

### FTS5 setup

`catalog/search.py` manages a SQLite FTS5 virtual table (`catalog_fts`). Its
columns, listed in `FTS_COLUMNS`, are of six kinds:

- `record_id`, not indexed, which is the key
- text fields of the record, in `FTS_TEXT_COLUMNS`, such as `title`,
  `part_title`, `responsibility`, `place` and `notes`
- text from related objects: `authors` (with every variant name), `subjects`,
  `publishers`, `series` and `identifiers`
- `same_words`, the words of those columns written another way: tied words
  closed up ("halevi" for "ha-Leṿi"), and what follows an apostrophe
  ("Israël" in "d'Israël"). A match here ranks as a match on the word
  itself.
- `stems`, the Hebrew words of those columns without their prefix letters.
  These are guesses, and some are wrong: "מספר" gives "ספר". A record found
  only through this column ranks below one with the word in the columns
  above. Among records of one kind of match, bm25 counts a hit here for half.
- `sounds`, the key of each word of those columns, in their order, and
  `written`, the same words as the record writes them, place for place.
  `written` is not indexed. It is how a page names the spellings it found.

### Indexing

The table holds words as `letters.words()` reads them, not the text as written.
`index_record()` adds or updates a single record. `reindex_records()` does the
same for several, and is called when an author, subject, publisher or series
they draw on changes. `reindex_all()` rebuilds the index, and
`remove_from_index()` deletes a single entry.

The container's entrypoint rebuilds the index at every start, so a deploy
applies a change to the columns, to the rule for letters or to the rule for
sounds. `ensure_fts_table()`, which runs before each search, rebuilds a table
whose columns are out of date. It does not notice a change to either rule: run
`manage.py reindex` after one in a local checkout.

### Searching

`read_query()` turns what was typed into a `Query` of FTS5 expressions:
`typed`, for records with every word as typed, and `every`, which also takes
another spelling of any of them. `find()` runs both and returns
`(record_id, rank)` tuples in two groups, the records with the words as typed
and the rest. `search()` gives the two as one list, and `search_records()`
gives it as `Record` instances. `filter_matching()` narrows a `Record` queryset
to both groups. `other_spellings()` names the spellings that found the second
group.

`catalog/results.py` keeps the two groups apart in every sort order and across
pages. The **Previous** and **Next** links of a record follow the same order.

When a search finds nothing, `catalog/nearby.py` looks for words in the index
whose keys differ from the typed one's mostly by vowels, and offers up to five
that find something.

Every word typed has to match, as a whole word or as the start of one. Each is
also tried closed up, without Hebrew prefix letters, and, for an ISBN, in its
other length. Those forms match whole words only. A query is cut to
`MAX_QUERY_WORDS` words.

`find()` orders the first group by the kind of match, and by bm25 within a
kind. `Query.kinds` holds an expression for each of the two better kinds: every
word, as typed or as the same word written another way (closed up, or an ISBN
in its other length), whole, in any column but `stems` and `sounds`; and the
same with each word as the start of a longer one. The rest of the group have a
word found only without a Hebrew prefix letter: in `stems`, or by the query
trying the word typed without one. A record is of the kind of its weakest word.
The second group is all of one kind, since each of its records has a word found
only by another spelling, and bm25 alone orders it. The rank `find()` gives
with a record id is the pair of kind and bm25 score, lower better in each.
`FTS_COLUMN_WEIGHTS` holds the bm25 weights by column.

## Testing

Run all tests:

```bash
just test
```

This runs `uv run pytest` with the Django settings module configured in
`pyproject.toml`.

Pass arguments through to pytest:

```bash
just test -x              # stop on first failure
just test -k "test_marc"  # run only matching tests
```

`just test` and `just test-e2e` build the stylesheet first. Both suites
need it: a unit test asserts the stylesheet URL carries a cache-busting
stamp, which reads the file from disk, and the browser suite renders
real pages.

The suites need no `.env`. `tests/environment.py`, which pytest loads
before the settings, sets `DEBUG=true` where the environment does not
set it, and the stylesheet build in `just tailwind` and
`./scripts/check.sh` sets it too, so a git worktree with no `.env` of
its own runs both. `just dev` and other `manage.py` commands read
`.env` and need one.

Every page is sent a Content-Security-Policy (`SECURE_CSP` in
`otzar/settings.py`), and the browser suite fails on anything the
policy refuses. A page's scripts are files under `static/js/`, loaded
with `<script src>`; an inline `<script>`, an `on*` attribute or a
`style` attribute is refused, and `tests/test_content_security_policy.py`
finds one in a template. htmx answers are swapped into a page whose
policy is already set, so a partial carries no script of its own: the
page's script listens for htmx's events instead.

### Fixtures and test data

`tests/fixtures/` holds answers the services gave, saved as they came: SRU
responses in `sru/` and `marc/`, Open Library's JSON in `openlibrary/`, and in
`title_pages/` the photograph the browser tests upload. Each file under
`marc/` is one record as a catalog sent it; `tests/marc_fixtures.py` says what
each was kept for, and `tests/test_marc_fixtures.py` checks that it still
shows that. `tests/candidates.py`, `tests/scans.py`, `tests/photographs.py`
and `tests/phones.py` make candidates, scans, JPEG photographs and phone links
for tests. Fixtures the browser tests share, such as `staff_user` and
`sample_record`, are in `tests/e2e/conftest.py`.

`tests/conftest.py` has six fixtures that every test uses, the browser tests
included:

- `isolated_response_cache` puts empty in-memory caches in place of the
  default cache, a file cache under `DATA_DIR`, and the site password gate's,
  so that nothing one test stores reaches another and the suite writes
  nothing to the developer's cache.
- `filesystem_media_storage` keeps media on the filesystem, even when `.env`
  names a bucket, in a temporary directory of the test's own that is removed
  when the test ends.
- `collected_static_files` gives WhiteNoise an empty `STATIC_ROOT`, so that it
  doesn't warn on every request that the directory is missing.
- `no_cover_lookup` keeps adding a book from asking Open Library for its
  cover. A test of what adding a book does with a cover sets the answer on the
  mock it yields.
- `site_password_off` turns the site password gate off, whatever `.env` sets.
- `open_library_has_nothing` has Open Library answer that it has no edition.
  A test of what Open Library gives sets the answer on the mock it yields.

### Mocking external APIs

pytest runs with `--disable-socket --allow-unix-socket` (`addopts` in
`pyproject.toml`), so a test that opens a network connection fails rather
than reaching a service. Unix sockets stay open for the database. A test of
the Anthropic API, an SRU catalog, VIAF or Open Library mocks the client or
the `httpx` call it makes, and one that needs an answer as a service gave it
reads it from `tests/fixtures/`.

`tests/e2e/conftest.py` allows the loopback addresses, where the live server
the browser tests run against listens. The block covers only the Python side:
the browser is a process of its own, and `tests/e2e/test_asset_delivery.py`
checks that a page asks nothing of another site.

### No live services

No test reaches a live service or needs an API key, so there is no marker for
one and nothing to run separately.

### Test data loading

`just load-test-data` runs a management command to load demo/test data into the
database.

## Linting and formatting

Lint check (reports issues without changing files):

```bash
just lint
```

Auto-fix lint issues:

```bash
just lint-fix
```

Format code:

```bash
just fmt
```

Run everything CI runs before pushing:

```bash
just check          # ./scripts/check.sh
just check-quick    # the same, without the browser tests
```

`scripts/check.sh` runs, in order: `ruff format --check`, `ruff check`, the
process-label check (`scripts/lint_process_labels.py`), zizmor on the
workflows, shellcheck on the shell scripts, `mkdocs build --strict`, the
stylesheet build, the unit tests and the browser tests. It stops at the first
step that fails. shellcheck is not a Python dependency: install it
(`brew install shellcheck`), or the step fails.

Python is linted and formatted with [Ruff](https://docs.astral.sh/ruff/).

### Pre-commit hook

Opt in by running:

```bash
./scripts/setup-hooks.sh
```

This symlinks `scripts/pre-commit` into `.git/hooks/`. The hook runs
`ruff format --check`, `ruff check` and the process-label check before each
commit, and blocks the commit on failure, printing how to fix it.

## Continuous integration

GitHub Actions runs three jobs in `.github/workflows/ci.yml` on every pull
request against `main` and on every push to `main`: `lint` (ruff check, ruff
format check, the process-label check, zizmor on the workflows, and
shellcheck on the shell scripts), `test` (unit tests), and `test-e2e`
(Playwright browser tests). All three are required status checks on `main`.

`test` and `test-e2e` compare the changed paths against the base commit and do
no work when every changed path is either under `.beads/` or a Markdown file.
Nothing in the application, the templates or the test suites reads either, so a
change confined to them cannot alter a test result. Markdown is still checked,
by the process-label step in `lint`, which always runs in full. Any other path
-- Python, templates, static assets, `pyproject.toml`, `uv.lock`, the workflow
itself -- runs both suites, and so does any change the comparison cannot
classify.

The three jobs always start and always report a result. A required status check
that never reports stays pending and blocks the merge, so the skip lives inside
the job rather than in a `paths-ignore` filter on the job or the workflow.

`test` and `test-e2e` build the stylesheet before running their suites,
and cache the downloaded Tailwind CLI between runs. `lint` does not:
nothing it runs renders a page.

A fourth job, `publish-image`, runs only on a push to `main`, once the three
have passed, and builds and pushes the image the instance runs; see
[Publishing an image](deployment.md#publishing-an-image).

A second workflow, `.github/workflows/docs.yml`, builds this documentation
with `mkdocs build --strict` on the same events, and on a push to `main`
publishes it to GitHub Pages.

## Checking a change to the deployment

CI runs shellcheck on the shell scripts but runs none of them. The order of a
start (check that the replica is the right one, restore a missing database,
migrate, reindex, serve) is in `entrypoint.sh`, with Litestream's
configuration from `litestream-config.sh`. The order of a deploy (snapshot,
then the new image) and of a rebuild (stop the app, move the database aside,
restore, start) is in `deploy/`. The Python they call is tested, in
`tests/test_check_replica.py` and `tests/test_snapshot_db.py`. The scripts
are not, so a change that breaks a deploy or a rebuild passes CI.

A change to `entrypoint.sh`, `litestream-config.sh` or anything under
`deploy/` is checked by hand with the rehearsal,
`scripts/rehearsal/rehearse.sh`. It runs the deployment on this machine: the
image built from a commit, that commit's `deploy/` files and host scripts,
Caddy at `https://otzar.localhost`, and moto in place of both S3 buckets. It
needs Docker; under Colima the host scripts run as root in Colima's VM. It
builds from a commit, never from the working tree, so commit the change
first. Then:

```bash
just rehearse up                  # build HEAD's image and deploy it
just rehearse deploy <commit>     # deploy another commit, snapshot first
just rehearse rebuild --latest    # move the database aside and restore it
just rehearse app task snapshot   # the daily snapshot and its test restore
just rehearse down                # remove the containers and moto's buckets
just rehearse clean               # down, then delete tmp/rehearsal/
```

`just rehearse` alone lists every action. There is no EC2 instance, so no
security group, role or DNS, and the scheduled jobs' timers are not installed;
`just rehearse app task <job>` runs a job as its timer would. Caddy's local
authority signs `https://otzar.localhost`, so a browser warns until its root
certificate, under `tmp/rehearsal/home/caddy/`, is trusted or the warning is
accepted.

## Justfile commands

| Command | Description |
|---|---|
| `just dev` | Build the stylesheet, then start the development server (`manage.py runserver`) |
| `just lan` | The same over HTTPS on the local network, to scan with a phone. It restarts when a Python file changes, except under `tmp/`. Needs `mkcert`, which makes the certificate for the computer's address on each run |
| `just test [args]` | Run tests via pytest (args passed through) |
| `just test-e2e [args]` | Run the browser tests in `tests/e2e/` (args passed through) |
| `just lint` | Lint check with ruff |
| `just lint-fix` | Lint with auto-fix |
| `just fmt` | Format code with ruff |
| `just check` | Run `scripts/check.sh`: everything CI's `lint`, `test` and `test-e2e` run, and the docs build |
| `just check-quick` | The same, without the browser tests |
| `just migrate` | Run database migrations |
| `just makemigrations [args]` | Create new migrations |
| `just shell` | Open Django shell |
| `just createsuperuser` | Create a Django superuser |
| `just tailwind` | Build Tailwind CSS (forced; `dev`, `lan`, `test`, `test-e2e` depend on it) |
| `just load-test-data` | Load test/demo data |
| `just cleanup-staging [--days N]` | Report what the staging sweep would delete (default: `STAGING_RETENTION_DAYS`) |
| `just cleanup-staging-apply [--days N]` | Delete what `cleanup-staging` reports. It cannot be undone |
| `just docs` | Serve this documentation locally, reloading on a change (`mkdocs serve`) |
| `just docs-build` | Build the documentation with `mkdocs build --strict`, which fails on a broken internal link |
| `just rehearse <action>` | Rehearse the deployment on this machine; see [Checking a change to the deployment](#checking-a-change-to-the-deployment) |

The recipes that reach the deployed instance are described in
[Deployment](deployment.md).
