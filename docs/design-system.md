# Design system

The interface is built from a small set of named values: colours, type
sizes, weights, radii and one shadow. This page says what each one is for.
The values themselves are in `assets/input.css`, in its `@theme` block, and
nowhere else.

Each group in that block starts by clearing Tailwind's defaults. A class
from outside the system, such as `text-gray-500` or `rounded-lg`, produces
no style at all, and `tests/test_design_system.py` fails on any template,
form or script that uses one.

## Type

The catalog is set in two families served from the site:

- **Otzar Sans**, for everything: Source Sans 3 for Latin, Greek and
  Cyrillic, and Assistant for Hebrew. The browser picks the face letter by
  letter, so a Hebrew word inside an English line, or typed into a search
  box, is set in Assistant without any markup.
- **Otzar Mono**, for MARC and identifiers: Source Code Pro.

Hebrew letters stand at about 95% of the height of a Latin capital. The
Hebrew face carries the adjustment itself, through `size-adjust`, so the
rule holds wherever Hebrew appears. Where each file comes from, and how to
upgrade one, is in `static/vendor/SOURCES.md`.

### Sizes

| Class       | Size / line height | For                                              |
|-------------|--------------------|--------------------------------------------------|
| `text-2xl`  | 24 / 32 px         | The page heading; the title on a record page, from md up |
| `text-xl`   | 20 / 28 px         | The title of the record a screen is about, below the page heading; the title on a record page on a phone |
| `text-lg`   | 18 / 28 px         | Section headings; a title in a row of results    |
| `text-base` | 16 / 24 px         | Reading text: notes, summaries; fields on a phone; a row of results or a browse list, under its title or heading |
| `text-sm`   | 14 / 20 px         | Interface text: navigation, buttons, filters, tables, field labels |
| `text-xs`   | 12 / 16 px         | Metadata, counts, badges, column headings        |

A text field is 16px on a phone and 14px from the `sm` width up. iOS zooms
the page into any field set smaller than 16px when it takes focus.

### Weights

- `font-normal` (400): running text and values.
- `font-medium` (500): buttons, labels, a name that leads a line.
- `font-semibold` (600): headings, and `<b>` and `<strong>`.

Column headings in a table are `text-xs font-semibold uppercase
tracking-wide text-muted`.

## Spacing

Spacing uses Tailwind's 4px step. The same distances recur:

- 1 to 2 (4 to 8px) inside a component: an icon and its label, a badge's
  padding.
- 3 to 4 (12 to 16px) between related items: a label and its field, the
  rows of a list.
- 6 (24px) between groups on a screen.
- 8 (32px) between the sections of a page.

Anything a person taps is at least 44px tall: buttons, fields, links in
navigation. The page sits in a `max-w-7xl` column with `px-4 sm:px-6
lg:px-8` at its sides.

Templates use logical properties (`ms-`, `me-`, `ps-`, `pe-`,
`text-start`) rather than left and right, so the layout follows the
direction of the page.

## Colour

Colours are named for their role, never their hue. Each role has a light
value and a dark value, and one class serves both modes: `text-muted` is
the secondary text colour whichever mode is on, so templates carry no
`dark:` colour classes.

Three rules decide which role a thing takes:

- **The accent means a person can act on it, or that it is selected.**
  Links, the primary button, the focus outline and the current tab or page
  are the accent. Nothing else is.
- **A state colour reports the outcome or condition of something.**
  Danger, warning and success mark an error, a gap or a completed step.
  They never mark an action, with one exception: `btn-danger`, for an
  action that removes or discards.
- **A category is not a state.** A source catalog, a scan type or a
  language takes a neutral badge, not a colour of its own.

### Neutrals

| Role       | For                                                        |
|------------|------------------------------------------------------------|
| `canvas`   | The page background behind panels                          |
| `surface`  | The page, panels, cards and fields                         |
| `subtle`   | A quiet fill: badges, an inset box, a table's detail row   |
| `hover`    | The fill under a row or a secondary button the pointer is on |
| `selected` | The fill of a selected row or a highlighted suggestion     |
| `line`     | Dividers and the borders of panels and cards               |
| `control`  | The borders of fields and secondary buttons                |
| `ink`      | Text                                                       |
| `muted`    | Secondary text: counts, labels, help text                  |

### The accent

| Role            | For                                            |
|-----------------|------------------------------------------------|
| `accent`        | The primary button, the focus outline, the marker of what is current |
| `accent-strong` | The primary button under the pointer           |
| `on-accent`     | Text set on the accent                         |
| `link`          | Link text                                      |

In light mode `link` and `accent` are the same blue. In dark mode `link` is
lighter, to read as text on a dark page, and `accent` is the fill a button
needs behind dark text.

### States

Each state has three roles: the colour itself, for text and icons; `-soft`,
a tinted background; and `-line`, the border of a notice.

| State     | For                                                       |
|-----------|-----------------------------------------------------------|
| `danger`  | Errors, failures, and actions that remove something       |
| `warning` | Something to check: a gap in a set, a long-pending scan   |
| `success` | Something done: a record saved, a set complete            |

### Contrast

Every pairing the interface uses meets WCAG AA, in both modes:

- `ink`, `muted`, `link` and the three state colours reach 4.5:1 on
  `surface`, `canvas`, `subtle`, `hover` and `selected`.
- `on-accent` reaches 4.5:1 on `accent` and `accent-strong`.
- Each state colour reaches 4.5:1 on its own `-soft` background.
- `control` and `accent` reach 3:1 against `surface`, `canvas` and
  `subtle`, so the edge of a field and the focus outline can be seen.

`tests/test_design_system.py` reads the values from the stylesheet and
checks each pairing, so a changed value that breaks one fails the tests.

## Radius and shadow

- `rounded-control` (6px): buttons, fields, badges, notices and small
  boxes.
- `rounded-panel` (8px): panels and cards.
- `rounded-full`: a count beside a tab.
- `shadow-overlay`: only for something that sits above the page, such as
  a list of suggestions under a field.

## Focus

Everything that takes focus shows the same outline: 2px of the accent,
2px out from the element. It is one rule in the stylesheet, on
`:focus-visible`, so it appears for the keyboard and in text fields, and
not after a mouse click on a button. Templates add no focus classes.

## Components

The stylesheet defines the pieces the templates repeat. Utilities come
after them, so a template can still give one a width or a margin.

| Component | Classes | What it is |
|-----------|---------|------------|
| Button    | `btn` with `btn-primary`, `btn-secondary` or `btn-danger` | Primary for the main action of a form or screen; secondary for the rest; danger for removing or discarding |
| Busy button | `btn-idle` and `btn-busy` inside a `btn` | Swaps the button's label for a spinner while its htmx request runs |
| Field     | `input`  | Text fields, selects and text areas. Django form widgets get it from `INPUT_CLASSES` in `ingest/forms.py` |
| Notice    | `notice` with `notice-danger`, `notice-warning` or `notice-success` | A message about the state of something. Ingest messages use `ingest/templates/ingest/_notice.html` |
| Badge     | `badge`, or with `badge-success` or `badge-warning` | A short label beside a value. Neutral unless it reports a state |
| Count     | `count` | A number waiting for someone, such as the scans in the queue: `on-accent` on the accent |
| Navigation link | `nav-link` | The main navigation in the header. The link to the page's section carries `aria-current` and is `ink` on `subtle` |
| Navigation bar | `nav-bar` holding `nav-bar-link`s | The main navigation below md, fixed to the bottom of the screen: an icon over each label, the current section in the accent |
| Menu item | `menu-item` | An entry in a menu that opens from a button, such as the account menu: a link, or a button in a form |
| Catalog frame | `frame` holding `frame-filters` or `browse-side`, then `frame-results` and `frame-preview` | Search and browse: what narrows the list, the list, and what is picked from it, side by side. Below 68.75rem the preview drops out. Below md the filters open as a sheet from a link to `#filters`, and a browse list's side column sits above its entries |
| Facet value | `facet-value`, with `facet-check`, `facet-label`, `facet-count` and `facet-bar` | A link that adds a value to the search or, carrying `aria-current`, takes it out. The bar is the count against the largest in its group, in the accent |
| Chip | `chips` holding `chip`, or `chip-chosen` | A short link set as a pill: a browse list on the catalog's front page, or a chosen filter that the link removes |
| Result row | `result`, with `result-title`, `result-subtitle`, `result-line` and `result-meta` | One record in the results, as a single link: its title, subtitle, romanized title and byline in full, then its year, language and shelf; from md up those three sit in a column of one width at the row's end |
| Other spellings | `results-also` in the heading; `results-spellings` | How many more records another spelling finds, beside the count of the words as typed, as a link to the line over those records; and that line, which names the spellings. On a phone the second count takes a line of its own |
| Nearest words | `results-nearby` | What stands in place of the results when nothing has the word typed: the nearest words the catalog has, each a link to its search with how many records it finds |
| Browse lists | `browse-lists` holding `browse-lists-link`s | Every browse list with its size, the one shown on `selected`: a column, or on a phone a row that scrolls sideways |
| Letters   | `letters` holding `letter`s | Narrows a browse list to the headings under one letter; the Hebrew ones run from the right. The chosen letter is filled with the accent, and one with nothing under it is not a link |
| Entry     | `entry`, with `entry-heading`, `entry-line` and `entry-count` | One heading in a browse list, as a single link: the heading, another form of it, and how many records it has |
| Record preview | `preview`, with `preview-fields` | The picked record beside the results; where the record came from is its last field. A row picked with the keyboard moves the focus to its heading, and Escape moves it back: `static/js/preview-list.js` |
| Shelf     | `shelf-box` | Where a copy stands, in the preview and on the record page: `catalog/templates/catalog/_shelf.html` |
| Record page | `record-page` holding `record-bar` and `record-columns`, which holds `record-card`, `record-copy` and `record-related` | The edition, this copy, and what else the catalog has. From 64rem up the copy stands beside the other two; below that they are one column |
| Record card | `record-card`, with `record-description`, `record-subjects`, `record-numbers` and `record-source` | The edition, set out like a catalog card: edition, imprint, extent, series and language run on in one paragraph in ISBD order, and subjects are numbered in line. A part that its place and form make plain has no visible label, only a name for a screen reader; a number keeps its label |
| Folded text | `folded-text`, `folded-rest` | A long summary or note cut to its first five lines, and the rest of a long run of numbers, each with a button that opens it. Without scripting nothing is folded |
| Candidate | `candidate-group` holding a `candidate-note` and `candidate`s, each a `candidate-body` with a `candidate-use` | The records a search found, set out like record cards with the button that chooses one at the side; on a phone it is under the card. Those that may be one book share a panel: `ingest/templates/ingest/_cards.html` |
| Offer     | `record-others` holding `offer`s, each an `offer-choice` with an `offer-about` | On the page that adds a book, the other records for it. Each has a box whose label says what ticking it adds, over the values and how that record compares; one with nothing to add has no box: `ingest/templates/ingest/_other_records.html` |
| Difference | `differs` on a `mark` | A fact on which two records for one book disagree: underlined, on the soft warning color. Nothing else is marked this way |
| Scan      | `scan`, with `scan-reading`, `scan-problem` and `scan-discard` | One scan in a list, as a row that opens to what it found: `ingest/templates/ingest/_queue_item.html` |
| Photo row | `photo-row`, or with `photo-row-open`, holding `photo-row-image`, `photo-row-text` and `photo-row-actions` | One photograph of a title page in the list on the title page screen: the photo small at the start, what was read from it beside it, its buttons at the end. The row whose reading is open above the list is on `selected`. Below 40rem the buttons go under the text and the row runs to the edges of the screen, as a scan does: `ingest/templates/ingest/_title_page_card.html` |
| Viewfinder read | `scan-success` | The barcode viewfinder, for a moment after it reads a barcode: outlined in `success` |
| Scan guide | `scan-guide` | The box in the barcode viewfinder that a barcode is held inside, 80% of its width and 40% of its height, with the picture around it darkened. Only the picture inside it is read, so its size matches the reader's in `static/js/barcode-scan.js` |
| Form fold | `form-more` on a `details` | Fields most records leave empty, folded under a line that names them. The line is 44px high, and its arrow turns when it is open |
| Volume    | `volume`, or with `volume-missing` | One volume of a set: a link to it, filled with the accent when it is the one on the page, dashed when it is not held |
| Set page  | `set-page` holding a `record-card` with `set-volumes`, each a `set-volume` with `set-volume-number` and `set-volume-name` | A set's volumes by number, title and year, in as many columns as fit, under the numbers of those missing: `catalog/templates/catalog/_set_volumes.html` |

Other components are patterns of utilities, each kept in one template or
partial:

| Component | Where | Notes |
|-----------|-------|-------|
| Page frame | `templates/base.html` | The header with the site name, the search box, the main navigation and the account menu; the main column; the footer. Below md the navigation moves to the navigation bar |
| Main navigation link | `templates/_main_nav_link.html` | One link, in the header or in the navigation bar, with the section marking and the queue's count |
| Page heading | each page | `h1` in `text-2xl font-semibold` |
| Link | each page | `text-link hover:underline` inside content; the main navigation uses `nav-link` and `nav-bar-link` |
| Related records | `catalog/templates/catalog/_related.html` | A few other records under what they share with this one, with a link to all of them in search |
| Tabs | `ingest/templates/ingest/_ingest_nav.html` | The current tab is `ink` over an accent underline |
| Table | `catalog/templates/catalog/_marc.html` | A MARC record, a field to a row, in `font-mono`; rows divided by `line` |
| Record form | `ingest/templates/ingest/manual_entry.html` | Short fields that go together sit in pairs from md up, such as the title and the romanized title, and each person's role beside the name; on a phone it is one column |
| Form field | `ingest/templates/ingest/_field.html` | A label in `text-sm font-medium` over the box, what to put in it in `text-sm text-muted` under it, and what is wrong with it in `danger` |
| Picker | `ingest/templates/ingest/_picker.html`, `static/js/picker.js` | Chooses from a list that opens under the box as a person types. What it holds is chips beside the box, each removed by pressing it. Where a new one can be added, the offer to add it is last in the list and never chosen by Enter alone |
| Catalog values | `catalog/templatetags/bidi.py` | `text_attrs` sets the direction and the language of a block holding one value; `bdi` isolates a value inside other text and marks both. What is copied from the book takes the record's language as an argument. A name or a subject takes none, and its script decides. `romanized_bdi` is for the romanized form of a name. `dir_attr` and `lang_attr` set one of the two |
