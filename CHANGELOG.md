# Changelog

## Unreleased

### Added

- Chunks follow Markdown headings, paragraphs and sentences. A sentence is only
  cut when it is longer than the chunk size. `--chunk-size` and `--overlap` are
  now upper limits instead of exact word counts.
- Chunks remember the headings they sit under. The heading words are searchable
  and are shown to the Claude adapter next to the citation.
- `docuquery search` shows ranked chunks without answering, with `--json`.
- `docuquery index` reuses the chunks of files whose SHA-256 has not changed and
  reports added, changed and removed files. `--rebuild` chunks everything again.
- `ask --json` sources also contain `source`, `start_line`, `end_line` and
  `heading`.

### Changed

- The index file format is now version 2. `ask` and `search` refuse an index
  from an older version; running `docuquery index` again replaces it.

### Fixed

- The extractive client altered quoted sentences: "3.5 litres" became
  "5 litres", "-5 degrees" became "5 degrees", and leading `**` was dropped.
- A heading directly above a paragraph was quoted as part of its first sentence.
- `--index` pointing at a document inside the indexed folder overwrote it.
- Corrupt index files, an index path that is a directory, unreadable documents
  and file names that are not valid Unicode caused a traceback.
- A UTF-8 byte order mark was kept as text, and a file holding nothing else was
  indexed as a chunk.
- Accented letters stored in decomposed form did not match the composed form,
  and words in scripts with combining vowel signs were split into letters.
- `--json` output replaced characters with `?` on consoles that cannot encode
  them. They are now written as JSON escapes.
- Files that are not valid UTF-8 were indexed with replaced characters without
  a warning.
- An interrupted save could leave a half-written index.
