# Changelog

## 0.2.0 - 2026-12-29

Indexes written by earlier versions are rebuilt the first time `docuquery index`
runs, because the index format changed (see "Changed").

### Added

- `docuquery status` lists the files that were changed, added or removed since
  the index was built. Exit code 0 means current, 1 means out of date.
- `docuquery eval <qa.jsonl>` reports recall@k and MRR for questions with known
  source files. An example is in `examples/eval/qa.jsonl`.
- `--source GLOB` and `--min-score SCORE` for `search` and `ask`.
- `index --force`, see "Changed".
- `ask --max-tokens` and `ask --timeout` (or `DOCUQUERY_TIMEOUT`) for
  `--llm anthropic`. Requests now time out after 120 seconds by default.
- `ask --json` has two new fields, `truncated` and `stop_reason`.
- `python -m docuquery` works.
- The package ships a `py.typed` marker.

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

- The index file format is now version 3.
  `ask` and `search` refuse an index from an older version; running
  `docuquery index` again replaces it.
- **Search results can differ from 0.1.0.** More plural forms now match their
  singular ("boxes", "patches", "indexes", "movies", "cookies"), and words are
  case-folded instead of lowercased ("STRASSE" matches "straße"). Stored index
  terms changed with it: "query" and "queries" are both stored as `queri`.
- **Extractive answers can differ from 0.1.0.** Sentences are no longer cut
  after abbreviations such as "Dr." and "e.g.", and lines of fenced code in
  Markdown files are no longer quoted.
- `docuquery index` refuses to replace an existing file that is not a docuquery
  index and exits with code 2. Pass `--force` to replace it anyway. A damaged
  index file falls under this rule too; before, it was replaced silently.
- A file that cannot be read no longer stops `docuquery index`. It is left out
  and a warning is printed.
- Symbolic links that lead to a file outside the document folder are left out
  with a warning. Before, their targets were indexed.
- Text output shows control characters as escapes such as `\x1b`. `--json`
  output is unchanged.
- The prompt sent by `--llm anthropic` has a new layout: every source and the
  question sit in tags named with a random marker, and the instructions say
  that source text is data.
- The version number is kept in one place, `docuquery.__version__`.

### Fixed

- `index --index <file>` replaced any existing file, for example
  `package.json`.
- A document could print terminal escape sequences through `search` and `ask`.
- A document could contain text that looked like another numbered source or
  like the question in the prompt sent to Claude.
- A reply from Claude that was cut off at the token limit was shown as if it
  were complete. It is now reported on stderr and in the JSON output.
- Index files with impossible values were loaded: `k1: NaN`, a chunk source such
  as `../../etc/passwd`, `start_line: -5`, and others. They are now rejected as
  malformed.
- The extractive client split sentences at "Dr." and "e.g." although the
  chunker did not.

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
