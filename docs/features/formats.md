# More formats: HTML, reStructuredText and JSON Lines

`docuquery index` reads six kinds of file. `.txt` and `.md` work as before.
New are:

| Extension | Read as | What becomes the heading of a chunk |
| --- | --- | --- |
| `.html`, `.htm` | The text between the tags. | `<h1>` to `<h6>`, as a path such as `Visiting > Tickets`. |
| `.rst` | reStructuredText, line by line. | Section titles, as a path. |
| `.jsonl` | JSON Lines: every line is one document. | The record's title field. |

Nothing has to be switched on, and there is no new dependency: the HTML is
read with the parser of Python's standard library, the other two with code in
`docuquery/formats.py`. Extensions are matched without regard to case.

The commands below run in a copy of this repository's `examples/` folder.
`examples/formats/` holds one small synthetic file of each kind. A test runs
every block on this page and compares the output.

```console
$ docuquery index examples/formats --index formats.json
warning: catalogue.jsonl: none of its 3 lines has text in the field 'text'; name the fields to index with --jsonl-text-field
Indexed 2 files into 9 chunks (93 distinct terms).
Index written to formats.json
```

The warning is about the JSON Lines file; [see below](#json-lines).

## HTML

```console
$ docuquery search "family ticket" --index formats.json --top-k 1
Query: family ticket

[1] visit.html:24-26  (score 3.703)  Visiting > Tickets
    - Adults pay six florins. - Children under twelve enter free. - A family ticket costs fourteen florins.
```

- **Text only.** Tags and comments are dropped, and so is everything inside
  `<script>`, `<style>`, `<template>`, `<svg>`, `<noscript>` and `<iframe>`.
  Hidden elements are dropped too, [see below](#hidden-text-and-pages-without-text).
  Character references such as `&amp;` are decoded. Attributes are not read,
  so the `alt` text of an image and the address of a link are not indexed.
- **Headings stay headings.** `<h1>` to `<h6>` start a new section. Their text
  is not part of the chunk text; it is the chunk's `heading`, which is indexed
  with the chunk (a chunk is found by the words of its headings) and shown in
  the results. A chunk never crosses a heading. A heading with nothing below
  it, and no deeper heading after it, becomes a one-line chunk of its own so
  that its words are not lost. The offline answerer does not quote it.
- **The `<title>`** is the heading of the text that stands above the first
  heading, and only of that text. A second `<title>` is ignored.
- **Lines.** A citation such as `visit.html:24-26` names lines of the HTML
  file: the line where the first text of the chunk is written and the line
  where its last line of text starts. A page that is written on one long line
  is still split into paragraphs at its block elements, but all its chunks
  cite line 1.
- **Layout.** Block elements (`<p>`, `<div>`, `<table>`, lists and so on), table
  rows and the terms of a `<dl>` begin a paragraph; `<br>`, list items and the
  descriptions of a `<dl>` begin a line. A list item starts with `- `. The cells of a
  table row are joined by a space, and the text of a `<button>`, `<select>` or
  `<textarea>` is set apart by one. Inside `<pre>` the line breaks and the indentation are kept.
  Elsewhere runs of white space become one space, and a line break in the
  file stays a line break.
- **Broken markup is not an error.** The parser reads what it can. As in a
  browser, a `<script>` or `<svg>` that is never closed hides the rest of the
  page.

- **The character set.** A file that is valid UTF-8 is read as UTF-8, whatever
  it declares. Any other file is read in the character set named by a UTF-16
  byte order mark, `<meta charset="...">` or `<meta http-equiv="Content-Type"
  content="...">` in its first 8192 bytes. As on the web, `iso-8859-1` means
  Windows-1252. If none is named, or an unknown one, or the bytes do not fit,
  the invalid bytes are replaced and the usual "not valid UTF-8" warning is
  printed.

### Hidden text and pages without text

An element with the `hidden` attribute or an inline `style="display: none"` is
left out with everything in it, because a reader of the page does not see it
and would not expect it in an answer. An inline `display` with another value
wins over `hidden`, and `hidden="until-found"` is kept, as in a browser. The
end of a hidden element is found by the rules browsers use for end tags that
are left out, so `<li hidden>` ends at the next `<li>`.

This is not a filter for hostile pages. Text hidden in any other way (a class
or a style sheet, `visibility`, white on white, a tiny font, off the screen) is
still indexed, and badly nested markup can be read differently than a browser
reads it. See [SECURITY.md](../../SECURITY.md).

An HTML file that has content but no visible text gives no chunk. A warning
names it on every run, and `--json` lists it under `notes`; the exit code
stays 0.

Limits: no JavaScript is run, so a page that builds its text in the browser
has none here. Navigation bars and footers are text too.

## reStructuredText

```console
$ docuquery search "boat fees" --index formats.json --top-k 1
Query: boat fees

[1] boats.rst:20-21  (score 2.715)  Boat house > Opening > Fees
    Hiring a boat costs two florins an hour. Members of the rowing club pay half.
```

- **Section titles** are a line of text with a line of one repeated
  punctuation character below it that is at least as long (`Fees` over
  `----`), or the same with a matching line above as well. As in docutils, the
  first style that appears is the top level, the next new style is one level
  below, and so on.
- **Left out:** the title lines themselves (they are the heading),
  transitions (a line of four or more punctuation characters between blank
  lines), comments, hyperlink targets (`.. _name: ...`), substitution
  definitions, the marker line of a directive (`.. code-block:: sh`,
  `.. image:: boats.png`) and the `:option:` lines directly below it.
- **Kept as written:** everything else, including what a directive contains
  (the code of a `code-block`, the text of a `note`), footnotes, and the first
  line of an admonition that carries text (`.. note:: Life jackets are
  required.`). The blocks of `raw`, `toctree`, `math`, `meta` and `index` are
  dropped. Inline markup such as `*emphasis*` and ``` ``code`` ``` is not
  removed.
- **Lines** in a citation are the lines of the `.rst` file.

Limits: this is a line classifier, not docutils. An underline shorter than its
title does not make a title (docutils accepts some of those with a warning).
Roles, substitutions and `include` directives are not resolved. Tables are
kept as the characters they are drawn with.

## JSON Lines

Every line of a `.jsonl` file that holds a JSON object is one document. Two
options of `index` say which fields are used:

| Option | Default | Meaning |
| --- | --- | --- |
| `--jsonl-text-field FIELD` | `text` | Field to index as the text of the record. Can be given more than once. |
| `--jsonl-title-field FIELD` | `title` | Field to use as the heading of the record's chunks. `''` for none. |

The example file has no `text` field, which is what the warning above said.
Its prose is in `summary`:

```console
$ docuquery index examples/formats --index formats.json --jsonl-text-field summary
Indexed 3 files into 12 chunks (116 distinct terms).
Changes: 0 added, 0 changed, 0 removed, 3 unchanged.
Index written to formats.json
$ docuquery search "knots drawings" --index formats.json --top-k 1
Query: knots drawings

[1] catalogue.jsonl:3  (score 5.408)  Knots for Beginners
    Forty knots with drawings, from the bowline to the monkey's fist.
$ docuquery ask "Who keeps the harbour light?" --index formats.json --top-k 1
Question: Who keeps the harbour light?

Answer (extractive):
  Twelve short stories about the keepers of one harbour light. [1]

Sources:
  [1] catalogue.jsonl:2  (score 5.177)
      Twelve short stories about the keepers of one harbour light.
```

- **A citation names the record:** `catalogue.jsonl:3` is line 3 of the file.
  The chunks of a record never contain text of another record. A long text is
  split into several chunks like a plain text file; all of them cite the same
  line.
- **A field name** is looked up as a key of the record. If there is no such
  key and the name contains dots, it is followed as a path: `page.path` finds
  `{"page": {"path": ...}}`.
- **Values.** A string is used as it is. A number or a boolean is written as
  JSON writes it. A list gives one line per string, number or boolean in it.
  An object, `null` or a missing field is no text.
- **Several text fields** are joined as paragraphs of the form `name: value`,
  in the order given, leaving out the fields a record does not have:

```console
$ docuquery index examples/formats --index formats.json --jsonl-text-field summary --jsonl-text-field author --jsonl-text-field price --jsonl-text-field page.path
Indexed 3 files into 12 chunks (137 distinct terms).
Changes: 0 added, 0 changed, 0 removed, 3 unchanged.
Index written to formats.json
$ docuquery search Fenwick --index formats.json --top-k 1 --json
{
  "schema_version": 1,
  "query": "Fenwick",
  "mode": "bm25",
  "results": [
    {
      "rank": 1,
      "score": 1.955,
      "citation": "catalogue.jsonl:2",
      "chunk_id": "catalogue.jsonl#1",
      "source": "catalogue.jsonl",
      "start_line": 2,
      "end_line": 2,
      "heading": "Harbour Lights",
      "text": "summary: Twelve short stories about the keepers of one harbour light.\n\nauthor: Odo Fenwick\n\nprice: 9.0\n\npage.path: /books/102"
    }
  ]
}
```

- **The fields are remembered.** They are stored in the index
  (`jsonl_text_fields` and `jsonl_title_field` in the index file), and a later
  run of `index` without one of the options uses the stored value, also with
  `--rebuild`, and says so. Give an option to change it;
  `--jsonl-text-field text --jsonl-title-field title` goes back to the
  defaults. An index of an older version is rebuilt with the fields it has. An
  index file that is missing or cannot be read has nothing to remember. (Version 0.5.0 went back to the defaults on every run.) When the
  fields differ from the ones in the index, the `.jsonl` files are chunked again even though they
  did not change; all other files are still reused. The summary line counts
  such files as unchanged, as the second `index` run above shows, because the
  files are.
- **A record without text** in the chosen fields is an empty document, like an
  empty file: it produces no chunk and does not change the exit code. One
  warning per file says how many there are, on every run, and `--json` lists
  the file under `notes`.
- **A line that is not a JSON object** (not JSON at all, or a list, a string, a
  number) is left out. The other lines are indexed, the file is listed under
  `skipped` with the line numbers (the first five), `partial` is true and the
  exit code is 3, on every run until the file is repaired:

```console
$ echo "not json" >> examples/formats/catalogue.jsonl
$ docuquery index examples/formats --index formats.json --jsonl-text-field summary --json
warning: skipped catalogue.jsonl: 1 of 4 lines is not a JSON object and was left out (line 4)
{
  "schema_version": 1,
  "index": "formats.json",
  "root": "examples/formats",
  "files": 3,
  "chunks": 12,
  "terms": 116,
  "reused": true,
  "added": [],
  "changed": [
    "catalogue.jsonl"
  ],
  "removed": [],
  "unchanged": 2,
  "undecodable": [],
  "skipped": [
    {
      "file": "catalogue.jsonl",
      "reason": "1 of 4 lines is not a JSON object and was left out (line 4)"
    }
  ],
  "partial": true,
  "notes": [],
  "vectors": null
}
```

Limits: one object per line; a pretty-printed JSON file is not JSON Lines and
every line of it is left out. There is no option to leave a `.jsonl` file out
of a folder, and all `.jsonl` files of one index share the same fields. The
extractive answerer quotes sentences of at least four words, so `ask` will
not quote a short value such as `author: Odo Fenwick`, although `search` finds
the record by it; index a field that holds sentences if you want answers.

## In Python

```python
from docuquery import index_documents

index_documents("scrape", "index.json", jsonl_text_fields=("summary", "author"),
                jsonl_title_field="title")
```

`docuquery.formats` has the readers themselves: `html_parts`, `rst_parts` and
`jsonl_parts` return the text of a document as parts (heading, text, and the
file line of every line of text), and `load_document(text, source).chunks()`
returns the chunks `index` stores.

## What changes for an existing folder

- Files ending in `.html`, `.htm`, `.rst` or `.jsonl` used to be passed over.
  They are now indexed, and `status` counts them. The first `index` run after
  an upgrade lists them as added; chunks of `.txt` and `.md` files are reused
  as before if the index was written by version 0.9.0 or later. An older index is
  built again as a whole. In an index of 0.9.0, files with a `>` in them and `.jsonl`
  files are read again once, to store where chunks begin in a block quote.
- HTML files indexed by version 0.8.0 or older are read again by the first
  `index` run after an upgrade, although they did not change, so table rows and
  buttons are separated and, if version 0.5.1 or older wrote the index, hidden text
  leaves it. Until that run the old text is still there, and `status` does not
  say so. The summary line counts these files as unchanged.
- `--index` may no longer be a path with one of these extensions inside the
  document folder, for the same reason it may not be a `.md` path there.
- The message for a folder without content now ends with
  `, nor any in .html, .htm, .rst or .jsonl files`.

## Exit codes

No new codes. For `index`:

| Code | When, for the new formats |
| --- | --- |
| 0 | Index written. Records without text and files that produced no chunks are not errors; `--json` lists them under `notes`. |
| 1 | No file of any supported kind produced a chunk; nothing was written. |
| 2 | An empty `--jsonl-text-field` name, like any other bad option value. |
| 3 | Index written, but at least one `.jsonl` line that is not a JSON object was left out. |
