# Vendored files

The scripts and fonts here are third-party files committed to the
repository rather than fetched from a CDN at page load.

## Scripts

HTMX and Alpine drive every interactive part of the site — barcode
scanning, queue polling, the ingest mode bar, dark mode, every htmx
swap. A CDN that does not answer leaves the page rendered and inert,
with no error a user can see or retry, and cataloguing happens at the
shelves on whatever wifi is there.

The barcode reader, `zxing-wasm`, is here for the same reason, and so
that every browser reads a barcode with the same decoder: ZXing-C++,
compiled to WebAssembly. Its script fetches the WebAssembly from
jsdelivr unless told otherwise; `static/js/barcode-scan.js` points it at
the copy here, and `tests/e2e/test_camera_scan.py` fails if reading a
barcode fetches anything from another site.

They are served by WhiteNoise from `static/vendor/` and compressed at
`collectstatic` time.

### Files

| File | Package | Version | Source URL | SHA-384 (base64, SRI form) |
|---|---|---|---|---|
| `htmx-2.0.4.min.js` | `htmx.org` | 2.0.4 | `https://unpkg.com/htmx.org@2.0.4` (redirects to `/dist/htmx.min.js`) | `sha384-HGfztofotfshcF7+8n44JQL2oJmowVChPTg48S+jvZoztPfvwD79OC/LTtG6dMp+` |
| `alpine-3.14.8.min.js` | `alpinejs` | 3.14.8 | `https://unpkg.com/alpinejs@3.14.8/dist/cdn.min.js` | `sha384-X9kJyAubVxnP0hcA+AMMs21U445qsnqhnUF8EBlEpP3a42Kh/JwWjlv2ZcvGfphb` |
| `zxing-reader-3.1.9.js` | `zxing-wasm` | 3.1.9 | `dist/iife/reader/index.js` in the package's npm tarball | `sha384-4bgR7L4gLLFj4JAqkIitb1UdvY6YljSWi2e40joYsNNWINRFTKQuWvMBMVIeFOgh` |
| `zxing-reader-3.1.9.wasm` | `zxing-wasm` | 3.1.9 | `dist/reader/zxing_reader.wasm` in the package's npm tarball | `sha384-e1dVFHrX4R8BrSuqYyKC65taezRJ6znlrUR+y30+08/evqUQM6lF441rMNJmrBbu` |

The HTMX and Alpine files were also fetched from
`https://cdn.jsdelivr.net/npm/<package>@<version>/<path>` and are
byte-identical to the unpkg copies, which is the check that the bytes
here are the published release and not something a single mirror served.
The `zxing-wasm` tarball matches the npm registry's `sha512` integrity
value for 3.1.9, and both files in it are byte-identical to the same
paths on jsdelivr.

`zxing-reader-3.1.9.js` is the reader-only browser build, which sets
`window.ZXingWASM`; the `full` build also writes barcodes and is twice
the size. The `.wasm` file must come from the same version as the
script.

`htmx.min.js` is the standard build, not `htmx.esm.js` or any extension
bundle. `cdn.min.js` is Alpine's browser build, which registers itself on
`window.Alpine` and starts on `DOMContentLoaded`; the `module.esm.js`
build does neither and is not a drop-in replacement.

The version is part of each filename, so upgrading changes the URL and no
browser holds a stale copy.

### Upgrading

1. Download the new version from the source URL in the table, into a new
   file named for that version.
2. Recompute the hash and confirm the same bytes come back from jsdelivr:
   ```
   curl -sSL -o static/vendor/htmx-<version>.min.js https://unpkg.com/htmx.org@<version>
   openssl dgst -sha384 -binary static/vendor/htmx-<version>.min.js | openssl base64 -A
   ```
3. Update the `<script>` tags in `templates/base.html`, this table, and
   the version assertions in `tests/test_views.py` and
   `tests/e2e/test_asset_delivery.py`. For `zxing-wasm`, take both files
   from the new version's npm tarball, check its `sha512` against the
   registry, and update the two `<script>` tags in
   `ingest/templates/ingest/isbn_scan.html`.
4. Delete the file for the old version.
5. Run `./scripts/check.sh`. The end-to-end tests load the pages with
   every off-origin request aborted, so a script that did not actually
   get vendored fails there rather than in a browser at the shelves.

### Licences

Neither minified bundle carries a licence banner, so the notices are
reproduced here, beside the files they cover.

`htmx-2.0.4.min.js` — Zero-Clause BSD, per `htmx.org@2.0.4/LICENSE`:

> Permission to use, copy, modify, and/or distribute this software for
> any purpose with or without fee is hereby granted.
>
> THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL
> WARRANTIES WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED
> WARRANTIES OF MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE
> AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL
> DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR
> PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER
> TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
> PERFORMANCE OF THIS SOFTWARE.

0BSD attaches no attribution condition; the notice is here because a
reader of this directory should be able to see what the terms are
without leaving it.

`alpine-3.14.8.min.js` — MIT, per `alpinejs/alpine` at tag `v3.14.8`:

> Copyright © 2019-2021 Caleb Porzio and contributors
>
> Permission is hereby granted, free of charge, to any person obtaining
> a copy of this software and associated documentation files (the
> "Software"), to deal in the Software without restriction, including
> without limitation the rights to use, copy, modify, merge, publish,
> distribute, sublicense, and/or sell copies of the Software, and to
> permit persons to whom the Software is furnished to do so, subject to
> the following conditions:
>
> The above copyright notice and this permission notice shall be
> included in all copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
> EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
> MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
> NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE
> LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
> OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
> WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

MIT requires that notice to travel with the code, which is what
committing it here does.

`zxing-reader-3.1.9.js` — MIT, per `zxing-wasm@3.1.9/LICENSE`, committed
beside it as `zxing-wasm-LICENSE`.

`zxing-reader-3.1.9.wasm` — the compiled ZXing-C++ library and
`zxing-wasm`'s C++ bindings, under the Apache License 2.0. The licence,
with those projects' copyright lines, is committed beside it as
`zxing-cpp-LICENSE`, from `src/cpp/LICENSE` in `Sec-ant/zxing-wasm` at
tag `v3.1.9`. ZXing-C++ at the commit that release builds,
`16f1d281f280700abb73ea14b16f6af197a98a09`, has no `NOTICE` file, so the
licence is all there is to carry.

## Fonts

The type is in `static/vendor/fonts/`, declared by the `@font-face` rules
in `assets/input.css`. A page set in fonts from another host shows in the
system's fonts whenever that host does not answer, and Hebrew in a system
font is no longer sized to match the Latin beside it.

### Files

| File | Font | Version | Source | SHA-384 (base64, SRI form) |
|---|---|---|---|---|
| `source-sans-3-3.052-upright.woff2` | Source Sans 3, upright | 3.052 | `WOFF2/VF/SourceSans3VF-Upright.ttf.woff2` in release `3.052R` of `https://github.com/adobe-fonts/source-sans` | `sha384-nFVblVTLZJ+xcR6xpqMrKSlcgSfpE2xIPiMQGuiQS34qoUicWnE9Ig8t3MRFSvLz` |
| `source-sans-3-3.052-italic.woff2` | Source Sans 3, italic | 3.052 | `WOFF2/VF/SourceSans3VF-Italic.ttf.woff2` in release `3.052R` of `https://github.com/adobe-fonts/source-sans` | `sha384-6rtNnM0sUYdVajAjwY6mxbs1Y7vM2WBo7h27ajgi2Fss/g3CnfxDEx5spHCNFVy4` |
| `source-code-pro-1.026-upright.woff2` | Source Code Pro, upright | 1.026 | `WOFF2/VF/SourceCodeVF-Upright.ttf.woff2` in release `2.042R-u/1.062R-i/1.026R-vf` of `https://github.com/adobe-fonts/source-code-pro` | `sha384-m5HZO20ParkuyHAR4Mu9ZA5s3nAZhlFrMb9UGmEN/wmnfJ4uMMseR/0Y0aLjMXdc` |
| `assistant-3.000-hebrew.woff2` | Assistant, Hebrew letters only | 3.000 | `https://fonts.gstatic.com/s/assistant/v24/2sDcZGJYnIjSi6H75xkzamW5Kb8VZBHR.woff2` | `sha384-P0FkKkb7PopyjhkzCMGmITR/ei0aEgzizhDlDf7I1dCYeYNpvtIJv/ZnGXyEVJwN` |

All four are variable fonts covering weights from 200 to at least 800.

The Adobe files are byte-identical in the release's WOFF2 zip and in the
repository tree at the release tag. They are served whole, as released:
both families carry the Reserved Font Name "Source" under the OFL, and a
subset is a Modified Version, which may not use that name. Each file
also holds Greek and Cyrillic, which the catalog has records in.

The Assistant file is the `hebrew` face that Google Fonts lists in
`https://fonts.googleapis.com/css2?family=Assistant:wght@200..800`.
Assistant has no reserved name of its own. The `size-adjust` in
`assets/input.css` is measured against this file.

What none of them covers falls to the system's fonts: Arabic script,
Hebrew cantillation marks, and the ALA-LC ligature halves U+FE20 and
U+FE21.

### Upgrading

1. Download the new release's file into a new file named for its
   version. For Assistant, fetch the Google Fonts stylesheet above with
   a browser's `User-Agent` (Google serves WOFF2 only to browsers that
   accept it) and take the URL of the face marked `hebrew`.
2. Recompute the hash with
   `openssl dgst -sha384 -binary <file> | openssl base64 -A`. For the
   Adobe fonts, confirm the same bytes come from the repository tree at
   the release tag.
3. Update the `@font-face` rules in `assets/input.css`, the preload in
   `templates/base.html`, this table, and `tests/test_views.py`.
4. When Source Sans 3 or Assistant changes, measure the Hebrew he (ה)
   and the capital H at weight 400 and set `size-adjust` so the Hebrew
   letter stands at 95% of the capital.
   `tests/e2e/test_type.py` checks the result in a browser.
5. Delete the file for the old version.
6. Run `./scripts/check.sh`.

### Licences

All three families are under the SIL Open Font License 1.1. Each
family's licence file, as published with it, is committed beside the
fonts: `source-sans-3-LICENSE.md`, `source-code-pro-LICENSE.md` and
`assistant-OFL.txt`. Each font also carries its copyright notice and a
pointer to the licence in its own name table.
