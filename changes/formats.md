### Added

- **More formats.** `index` now also reads HTML (`.html`, `.htm`),
  reStructuredText (`.rst`) and JSON Lines (`.jsonl`), with no new
  dependency. HTML is reduced to its text by the standard library's parser:
  scripts, styles and comments are dropped and `<h1>` to `<h6>` become the
  heading path of the chunks below them. reStructuredText section titles
  become headings too; comments, targets, transitions and directive markers
  are left out. In a JSON Lines file every line that holds an object is one
  document, cited as `file.jsonl:<line>`. Citations of all three name lines
  of the file that was indexed. See `docs/features/formats.md`.
- `index --jsonl-text-field FIELD` (default `text`, repeatable, dotted paths
  such as `page.body`) and `index --jsonl-title-field FIELD` (default
  `title`) choose the fields of a JSON Lines record. The same as
  `jsonl_text_fields` and `jsonl_title_field` of `index_documents()`. The
  index file stores them as `jsonl_text_fields` and `jsonl_title_field`; when
  a run uses other fields, only the `.jsonl` files are chunked again.
- `docuquery.formats`: `html_parts`, `rst_parts`, `jsonl_parts`,
  `load_document` and `JsonlFields`. `IndexUpdate.ignored` lists JSON Lines
  files with records that have no text in the chosen fields.
- `examples/formats/`: one synthetic file of each new kind.

### Changed

- **Files ending in `.html`, `.htm`, `.rst` or `.jsonl` in a document folder
  were passed over and are now indexed.** The first `index` run after the
  upgrade lists them as added, and `status` compares them as well. Stored
  chunks of `.txt` and `.md` files are reused as before; the index format is
  still version 4.
- **A `.jsonl` file in the folder can now change the result of `index`.** A
  line that is not a JSON object is left out, the file is listed in `skipped`
  and the exit code is 3 ("partial result"), on every run. Records without
  text in the chosen fields only give a warning on stderr; the exit code
  stays 0.
- **`--index` may not be a `.html`, `.htm`, `.rst` or `.jsonl` path inside the
  document folder** (exit code 2), as it already could not be a `.txt` or
  `.md` path there.
- The message `no .txt or .md content found under <folder>` now continues
  with `, nor any in .html, .htm, .rst or .jsonl files`. Its first words are
  unchanged.
