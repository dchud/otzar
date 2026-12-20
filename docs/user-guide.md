# User guide

A guide for catalogers and community members using the otzar catalog.

## Searching the catalog

The search bar is available on the home page and at `/search/`. Type any
combination of title, author, subject, or other terms to search across all
records.

### Search tips

- **Hebrew and romanized forms both work.** A record cataloged as "משנה תורה"
  will also appear when you search for "Mishneh Torah," if the record gives
  both forms.
- **A word matches every word that begins with it, in every field.**
  Searching for "Ramb" finds records carrying "Rambam" anywhere: titles, the
  titles of parts and series, any form of an author's name, the statement of
  responsibility, subjects, publishers, places, notes. The match runs from the
  start of a word: "amba" does not find "Rambam". A whole-word match counts for
  more than a prefix match in the ranking, so records carrying the word itself
  are usually listed before records carrying only a longer one.
- **Accents, vowel points and marks inside a word make no difference.**
  "Yisrael" finds "Yiśraʼel", "Ivrit" finds "ʻIvrit", and "בראשית" finds
  "בְּרֵאשִׁית". An abbreviation can be typed with or without its mark:
  "רמב״ם", "רמב"ם" and "רמבם" find the same records.
- **A word with a hyphen can be typed as one word.** "halevi" finds "ha-Leṿi",
  and "ha-Levi" finds "Halevi". Each part is also a word of its own, so "levi"
  finds both. Initials work the same way: "USA" finds "U.S.A."
- **Numbers can be typed as they are printed.** An ISBN is found with or
  without its hyphens or spaces, and in its 10-digit or 13-digit form.
- **Hebrew prefix letters are stripped.** Hebrew attaches ב, ה, ו, כ, ל, מ
  and ש to the front of a word, and the index cannot tell them from the
  word. So every Hebrew word is also indexed with up to two of those
  leading letters removed, as long as two letters remain: a search for
  "ספר" finds "הספר", "בספר" and "ובספר". A stripped match counts for half
  a written one, so records with "ספר" as written come first. A search
  word that begins with those letters is also tried without them, as a
  whole word: "הכוזרי" finds "כוזרי", and "הספר" finds "ספר" but not
  "ספרים" — for that, search "ספר".
- **Where the stripping is wrong.** It cannot tell a prefix from the first
  letter of a word. "מספר" (a number) is also indexed as "ספר", so a search
  for "ספר" returns records with "מספר"; "שמים" is also indexed as "מים"
  and "משה" as "שה". Such records rank below those carrying the word you
  typed. Stripping stops when fewer than two letters would remain, so "הר"
  is never reduced to "ר". Construct forms and plurals that change the end
  of the word ("תורת", "תורות") are not covered: search for the form as
  written.
- **Combine terms to narrow results.** Searching "Maimonides philosophy"
  finds records matching both words, wherever each one is. Quotation marks do
  not make a phrase. A search uses the first 32 words typed.

### Other spellings

Hebrew and Yiddish are written in Latin letters in many ways. A search finds
the other spellings of each word along with the one you typed:

- Records with the word as you typed it come first, in whatever order the
  results are sorted. The heading counts them, and then those with other
  spellings: "26 results for “Chaim”, and 33 with other spellings".
- Records found by another spelling come after them, sorted the same way,
  under a line that names the commonest of those spellings: "Other spellings:
  Ḥayim, Haim, Hayyim". The count in the heading is a link to that line.
- Filters, and the numbers beside them, cover both.
- With several words, a record that has another spelling of any one of them
  comes after the line.

Two things make a spelling another spelling of the same word:

- **A rule for letters that sound alike**, in words of four letters or more:
  ch, kh, ḥ and h; ts, tz and z; sh and sch; f and ph; t and th; v and w; y
  and j; k, q and a hard c; one letter or two; with or without a silent h at
  the end; y or i after a vowel; and the endings -sky, -ski and -skii. In
  Hebrew letters, one vav or yod is the same as two.
- **A list of words**, for differences the rule does not cover, such as
  Shabbat, Shabbos and Sabbath, Moshe and Moyshe, or חכמה and חוכמה. Whoever
  runs the catalog can change it: see
  [The list of other spellings](administration.md#the-list-of-other-spellings).

A word in Latin letters does not find the same word in Hebrew letters unless
the record has both.

When nothing in the catalog has a word, in any of its spellings, the page
offers the nearest words the catalog does have, each as a search: "Bialistok"
offers "Bialystok".

## Browsing the catalog

The browse page at `/browse/` has a list for each way into the collection:
authors, titles, subjects, series, publishers, places, dates and shelves. It
opens on the authors. Each entry shows how many records it has.

- **Open an entry** to see its records in the catalog, narrowed to that entry.
  From there you can add filters or search within them. On a wide screen, the
  records of the entry you pick appear beside the list first. Picked with the
  keyboard, they take the focus as well, and Escape goes back to the list.
  Search results work the same way.
- A **title** opens its record.
- A **set** in the series list opens a page that lists its volumes and the
  numbers of any that are missing, and the list says how many those are. A
  publisher's series has no missing volumes, since it is not something to
  complete.
- **Find a heading** by typing any part of any of its names. An author is found
  by the Hebrew name, the romanized name or a variant spelling, and the list
  shows the name that matched. Accents, marks and hyphens make no difference,
  and letters that sound alike are the same, as in search: "chaim" finds
  "Ḥayim". The list of words with other spellings is not used here.
- **Jump to a letter**, Latin or Hebrew, on a long list.

Lists file by the letters of each heading. Accents, quotation marks and the
signs for alef and ayin do not count. Numbers come first, then Latin letters,
then Hebrew, then other scripts. Dates are listed by decade, oldest first. Any
list that counts records can also be put in order of most records first.


## Viewing a record

A record's page has three parts.

**The book**, set out like a card in a card catalog: the title and romanized
title, the people who made it with their roles, the publisher, place and date,
the size, series and language, then the summary, notes and subjects, and last
the call numbers, ISBN and other numbers. People and subjects are links to the
catalog's other records under them. A series is a link to its records too, or,
when it is a set, to the page that lists its volumes. A book in a set shows the
set's volumes, with the ones not held marked. The last line says which
library's catalog the record came from and opens the MARC record it sent.

**This copy**: the shelf, the photograph of the title page, your notes, and
marks of ownership such as a bookplate or a dedication.

**In the catalog**: a few other records by the same people and on the same
subjects. When there are more, a link opens all of them, this record included.

Record URLs include a stable identifier and a human-readable slug, e.g.
`/catalog/otzar-3f8a/mishneh-torah-rambam/`. The identifier is the permanent
reference; the slug is cosmetic.


## For catalogers

Cataloging features require a login. Go to `/accounts/login/` and sign in with
the account provided by your administrator.

Once logged in, the ingest interface is available at `/ingest/`.

### Adding records

There are three ways to add a record. They can be used in any combination for a
single item.

#### Manual entry

Go to `/ingest/new/`. Fill in the bibliographic fields (title, author,
publisher, date, etc.) directly. Use this when you have the information at hand
or when barcode and OCR methods do not produce a match.

#### Scan or enter an ISBN

Go to `/ingest/scan/`. Use your phone or laptop camera to scan the barcode on a
book. The app reads the ISBN from the camera feed and searches three external
catalogs (National Library of Israel, Library of Congress, Deutsche
Nationalbibliothek) for a matching bibliographic record.

You can also type the ISBN, with or without hyphens and spaces. The last digit
of an ISBN is calculated from the others, so the app can usually tell when a
number has been mistyped, and says so without searching. Some books are printed
with a wrong ISBN. Search for those by title page instead.

What the catalogs have appears under the box; see
[Choosing a record](#choosing-a-record). Books scanned with your phone are
listed below it. If no catalog has the book, you can photograph the title page
or enter the record manually.

If a catalog did not answer, the page says which one could not be searched. The
book may be there: use **Search again** in the review queue later.

#### Title page photograph

Go to `/ingest/scan-title/`. Photograph the title page with your phone camera.
The image is sent to the Anthropic API, which returns structured metadata:
title, author, publisher, place, date, and romanized forms. That metadata
drives a search against external catalogs (National Library of Israel, Library
of Congress) to find matching records.

The Library of Congress can be searched in Latin letters only. A book with a
Hebrew title is looked up there by its romanized title, so check **Title
(romanized)** before searching. Diacritics make no difference.

The records found are listed with the ones most like the title page first. Each
says what agrees with the title page and what differs. **Change**, above the
list, goes back to the details that were searched for.

The photograph leaves your machine to be read. Nothing else about the book
is sent with it, and the ISBN and manual paths do not use it at all.

Best for older materials without ISBNs. The image is resized client-side before
upload for speed.

The photograph must be a JPEG, which is what phone cameras and the resized
image produce. The app checks the file when it arrives, and the page says so if
the file is damaged, is not a JPEG, or is too large to be read.

If the photograph cannot be read, the page says why. When the reason is the
photograph, take a sharper one. When it is the reading service, the photograph
stays on the page: choose **Run OCR** again later.

### Choosing a record

The same cards show what was found after a barcode, after a title page and in
the review queue. Each is set out like the page of a record in the catalog,
under the name of the catalog it is from. **Notes and MARC** opens the rest of
it.

Several records can be for one book, from different catalogs or from one. Those
are grouped, and a line above them says what they differ in, such as year,
edition or number of pages. The same facts are underlined in each record, so
check those against the book in your hand. Only a fact that two records both
give, and disagree on, is marked. What a record leaves out is listed under it,
after **Not given**.

A book you already have is marked **Already in the catalog**, with a link to it
and its shelf. You can still add it, which makes a record for another copy.

**Use this record** opens the record on a page of its own. Choose the one that
describes your book best; the others can fill in what it leaves out, as the
next section says. Nothing is added until you press **Add to catalog** there. The page asks for the shelf, offering
the last three you used, and for notes on your copy. Both can be left empty. It
may also ask about the author; see
[Names already in the catalog](#names-already-in-the-catalog). Afterwards you
are back where you chose the record, with a link to the one just added.

### Adding details from other catalogs

When other records may be for the same book, the page has a section for them,
**Add details from other catalogs**. Each one has a box, and the words beside
the box say what ticking it adds, such as "Add the romanized title and LCCN
from the Library of Congress". The values are shown under it.

- A record you tick fills in what the one you chose leaves out. It changes
  nothing that the one you chose already gives.
- If two give the same detail, the first in the list is used.
- Under each is whether it agrees with the one you chose, or what it differs
  in. A different year, edition or number of pages can mean a different
  edition of the book. Leave that one out.
- Subjects are added only when the record you chose has none. A name gets its
  romanized form only when the other record gives the same name in its own
  script.
- Every ISBN is kept, and each library's own number for the book, so that the
  book is recognized if you scan it again.

The page of the new record says at the end where it came from, such as "Record
from the National Library of Israel; romanized title and LCCN from the Library
of Congress". Press that line to see the records as those catalogs sent them.
If you rewrite a detail yourself, it is no longer credited to the catalog.

### The review queue

Scans (both barcode and title page) land in a review queue at `/ingest/queue/`
rather than being added to the catalog immediately. This supports a workflow
where one or more people scan books on their phones while another person
reviews the matches on a laptop.

Each scan is one row: the title, how many records were found and in which
catalogs, and who scanned it. The newest is open. Press a row to open or close
it. A title page scan also keeps its photograph and what was read from it,
under **Read from the title page**.

From the queue, you can:
- **Use this record**: look over a match and add it to the catalog.
- **Search again**: repeat the search with the same details. This is offered
  when nothing was found, and when a catalog could not be searched. If a
  catalog fails again, the records it gave before are kept.
- **Discard** a scan: reject it if it was a mistake or if no usable match was
  found.

Discarding a scan in the queue takes it out of the queue at once. Its row and
its photograph are kept for a retention period, so the queue can tell a scan
you rejected from one that was never taken, and are then deleted. The queue
states the period under its list: 30 days unless the site's administrator has
set another.

Discarding a title-page photo on the scanning page deletes the photograph at
once. Only the row recording the scan waits out the retention period.

A scan you photographed but never added or discarded is kept for as
long as it takes you to come back to it. It is unfinished work rather
than rejected work, and nothing deletes it.

### Using your phone

On a computer, the ISBN and title page screens each show a QR code. Scan it
with your phone to open the same screen there, signed in as you. There is no
address to type and no password to enter.

Each code signs in one phone, and works for a few minutes. The page keeps
showing new ones. If your phone says **Scan a new code**, reload the page on
the computer and scan the code it shows. For another phone, scan again.

The phone stays signed in for 12 hours. It can add and edit records, but not
delete them.

Typical workflow:
1. Log in on your laptop and open the ISBN or title page screen.
2. Scan the QR code with your phone.
3. Walk to the shelves and scan barcodes or photograph title pages on your
   phone.
4. Return to your laptop and review the queue.

### Series

A series is either a set, which is one work in several volumes, or a
publisher's series, which is a name on separate books. The app decides which
from the catalog record, and you can correct it. Log in, then:

- On a set's page, choose **Edit**.
- When the catalog is showing the records of a publisher's series, choose
  **Edit series**.

The same page adds volumes to a set.

After cataloging one volume, you can indicate which other volumes you hold
without repeating the full search for each. For example, after finding volume 1
of a 13-volume set, mark "I have volumes 1, 3, 5, 7" or "I have all 13." The
app uses known series metadata (title, publisher, total volumes) to streamline
lookup of additional volumes.

A volume is missing when you have entered it without having it, when its
number falls between two volumes you have, or when the set's total says there
are more. An administrator sets the total, in the admin.

### Names already in the catalog

One person can be written many ways, and the catalog keeps one entry for each
person with every form of the name. On the page that adds a book, the app
compares the name the book is entered under with the authors already in the
catalog:

- If one author has the same name or the same romanized name, that author is
  selected.
- If it is less certain, because several authors match or the name is only
  listed as a variant, the possible authors are shown for you to choose from.
- You can always choose to add the name as a new author.

Filing a book under an existing author adds the form of the name the book came
with, so the next book with that form is matched too.

The book's other names are matched by the same rule without asking. A name that
matches one author with certainty goes under that author. Any other becomes a
new author.

When you enter or edit a record by hand, the form offers people, publishers,
subjects and shelves the catalog already has as you type. Those spelled with
letters that sound alike come last in the list: typing "Grade, Chaim" offers
"Grade, Ḥayim". It is only an offer. The name as you typed it can still be
added as a new one.

### Editing a record

To edit an existing record, go to `/ingest/edit/<record-id>/`. This opens the
same form as manual entry, pre-filled with the record's current data.


## Physical locations

Each record can have one or more physical locations describing where the item
is shelved. Locations are freeform text, not a fixed hierarchy.

For consistency, adopt a convention within your community. A common pattern is:

```
Floor 1, Main Hall, Shelf A
Floor 2, Study Room, Shelf B
Floor 1, Rare Books, Case 1
```

Use whatever scheme makes sense for your space. The location browse view groups
items by their location text, so consistent labeling helps items appear
together correctly.

If your community later develops a more structured location scheme (building,
floor, room, shelf, section), the system can be extended to support it.
