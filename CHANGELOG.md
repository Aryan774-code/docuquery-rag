# Changelog

## 0.10.0 - 2027-01-02

**The index has to be rebuilt.** Run `docuquery index <dir>` once after the
upgrade, with `--embedder` if you use `--hybrid`. Until then `ask`, `search`,
`status` and `eval` stop with exit code 2 and say so. The chunk settings and the
JSON Lines fields are kept. The text and the lines of the chunks, search results and
scores stay the same, so vectors are reused. The index file format is now version 8,
because each chunk stores what its text does not show: the columns of a table that began
before it, its numbered list items and its HTML table rows.

### Fixed

- **A number in a list no longer changes a value in the answer.** If a chunk began inside
  a numbered list whose items do not end with a full stop, the offline answerer took the
  number of the next item for the end of the sentence: "Turn the valve H to mark 80" was
  quoted as "Turn the valve H to mark 80 9." This happened since 0.8.1.
- **Every row of a long table can be found.** Only the rows in the same chunk as the
  header had the names of their columns. Asked "What is the timeout of E100?", the answer
  was the first rows of the table, because "timeout" matched there, and the row of E100 was
  missing. Rows of every chunk now have the names.
- **Short rows are quoted.** A row of fewer than four words, such as `E100 | 300`, was
  left out like a fragment of a sentence. It now counts if one of its cells has a word of
  the question.
- **Rows of HTML tables are rows.** `<tr><td>E100</td><td>300</td></tr>` was also left out
  as too short. It is now quoted, with the names of its columns if the table has a row of
  `<th>` cells: `Code: E100 | Timeout: 300`. With `colspan` or `rowspan` in the way, the
  row is quoted without names.
- The names of a table in a list item, `- | Plan | Storage |`, no longer begin with the
  mark of the item.

## 0.9.2 - 2027-01-02

Only the answers of the offline answerer change. An index of 0.9.0 or 0.9.1 can be used as
it is, and search results and scores stay the same.

### Fixed

- **Rows of a table no longer push out the sentence that has the answer.** Since 0.8.1 a
  row is quoted with the names of its columns, and these counted as a match in every row.
  Asked "Which exit code is used for an interrupted run?", a table with a column "Exit
  code" filled all three places of the answer with its rows. The names now count for a row
  only if no other row of the table matches the same words and more in its cells. The best
  row is quoted as before, and a question about two rows still gets both.

## 0.9.1 - 2027-01-02

The index format did not change and an index of 0.9.0 keeps working. Run
`docuquery index <dir>` once after the upgrade if your documents have block quotes: files
with a `>` in them and `.jsonl` files are read again, the others and the vectors are
reused. Search results and scores stay the same.

### Fixed

- **A sentence in a long block quote is no longer cut where a chunk begins.** If a chunk
  began in the middle of a line with a `>`, the offline answerer ended its first sentence
  at the end of that line: "It has been open since" was quoted without the "1998." of the
  next line. Each chunk now stores how many `>` stand before its first word
  (`quote_depth` in the index file).
- **In a plain text file, a number after the `>` of a quote is not "more than".** If the
  line before it had no `>` of its own, or the chunk began in that line, "> 2004." at the
  end of a quote came back as "near > 2004.". Outside a quote, "> 5 kg" is still kept.

## 0.9.0 - 2027-01-02

**The index has to be rebuilt.** Run `docuquery index <dir>` once after the
upgrade, with `--embedder` if you use `--hybrid`. Until then `ask`, `search`,
`status` and `eval` stop with exit code 2 and say so. The chunk settings and the
JSON Lines fields are kept, and vectors of text that did not change are reused.
The index file format is now version 7, because files can be cut into other chunks.

### Changes you may notice

- **`index_documents()` no longer replaces any file it is pointed at.** The Python
  function wrote the index over a document or over a `package.json`, where the
  command refuses. Now it raises `ValueError` as well. To replace a file that is not
  an index, for example a damaged one or an empty temporary file, pass the new
  argument `force=True`. A document inside the folder is never replaced.
- **A year in front of an entry is kept.** "1998. The hall opens." was quoted as "The
  hall opens.". A number of four digits or more is no longer removed as a list number.

### Fixed

- **A code block in a list no longer hides the rest of a Markdown file.** If the
  closing fence was indented further than the opening one, or the block began on the
  line of the list item (`` - ```sh ``), everything below counted as code: its
  headings were lost and it was never quoted. A block indented by four spaces, as
  below `1.  Run:`, was not seen as code and was quoted as an answer. Fences are now
  counted from the text of their list item. A block in a list that is never closed
  ends with the list.
- **A chunk no longer ends in front of a number that starts a line.** 0.8.1 keeps the
  year in "open since" and "1998. It seats" on the next line, but in a longer text a
  chunk could still end between the two, and the year was missing again.
- **"More than" at the start of a line is not a quote in plain text.** "if the reading
  is" with "> 39 degrees" on the next line was quoted without the temperature. In a
  Markdown file such a line is a block quote, as before.

## 0.8.1 - 2027-01-02

The index format did not change. Run `docuquery index <dir>` once after the upgrade if the
folder has HTML files: they are read again, and everything else is reused. Most of the
changes are in the answers of the offline answerer; `--llm anthropic` only sees the
difference in HTML text.

### Changes you may notice

- **A question is no longer the answer to itself when it is in bold or in quotes.** In a FAQ
  with "**How do I reset my password?**" above the answer, the question came back first.
  The same goes for a question in a link, as in a table of contents. A statement that
  ends with a quoted question is still quoted.
- **A table is quoted row by row.** One match in a Markdown table returned the whole table on
  one line. Now the matching rows are returned, with the names of the columns:
  "Plan: Plus tier | Storage: 50 GB". Rows of HTML tables and the terms of a `<dl>` are
  separated as well.
- **One warning for a Windows junction that leads outside the folder.** It gave a warning
  for every document there, after listing the whole folder. An outside folder without
  any documents now gives the warning and exit code 3 too.

### Fixed

- **A year at the start of a line is not a list number.** "after the flood of" with "1987. It
  was rebuilt" on the next line was quoted as "after the flood of", without the year. In a
  paragraph only the number 1 starts a list, and only the next number goes on with it.
- **A sentence in a block quote may go on to the next line.** Each line with a `>` was quoted
  as a sentence of its own, and an empty `>` line ended up in the text.
- **Buttons and other form fields end a word in HTML.** "Save" and "Cancel" on two buttons were
  indexed as "SaveCancel" and not found.

### Security

- **An error message could show part of the embeddings key.** If a server repeats the key in
  an error, it is replaced by `***`. The message was cut to 300 characters first, so a key
  at that place lost its end, was not recognised and was printed in part. The key is
  replaced first now, and one that is cut off at the end of what is read is left out.

## 0.8.0 - 2027-01-02

**The index has to be rebuilt.** Run `docuquery index <dir>` once after the
upgrade, with `--embedder` if you use `--hybrid`. Until then `ask`, `search`,
`status` and `eval` stop with exit code 2 and say so. The chunk settings and the
JSON Lines fields are kept, and vectors of text that did not change are reused.

### Changes you may notice

- **The offline answerer no longer quotes headings.** "How do I cancel an order
  within a day?" was answered with the heading "How to cancel an order within a
  day". Headings of four words or more came back, although the documentation said
  they never do. An answer can now be shorter, and if only a heading matched it is
  "No sentence in the retrieved passages matches the question." In Markdown, a line
  directly above a line of `---` is a heading too. Nothing changes for
  `--llm anthropic`.
- **`index` keeps the chunk settings of the existing index.** After
  `index docs --chunk-size 40 --overlap 10`, the update that `status` advises went
  back to 120 and 30. Now both values are kept unless one of them is given, also
  with `--rebuild` and after an upgrade, and the run says so. The same goes for
  `index_documents()`, whose `chunk_size` and `overlap` now default to `None`. To go
  back to the defaults, give `--chunk-size 120 --overlap 30`.
- **A word with a soft hyphen in it is one word.** "co-operate" with an invisible
  hyphen, common in web pages, was indexed as "co" and "operate" and not found as
  "cooperate". The word joiner and the zero-width no-break space are ignored as well.
  The index file format is now version 6.

### Fixed

- **A Windows junction no longer makes `index` read a folder again and again.** With
  a junction to a folder above it, two documents became 37 and the run ended with
  exit code 3. A folder that is reachable in two ways is now indexed once, under its
  own path. A junction that is the only way to a folder inside the document folder is
  still followed, and one that leads outside still gives a warning and exit code 3.

## 0.7.0 - 2027-01-01

**The index has to be rebuilt.** Run `docuquery index <dir>` once after the
upgrade, with `--embedder` if you use `--hybrid`. Until then `ask`, `search`,
`status` and `eval` stop with exit code 2 and say so. The JSON Lines fields are
kept, and vectors of text that did not change are reused.

### Changes you may notice

- **Contractions no longer leave stray words behind.** "I've lost my password"
  searched for "ve" and could rank a page with "we've" above the one about
  passwords. "I've" now counts as "I", "isn't" as "is" and "won't" as "will", in
  documents and questions, with a straight or a curly apostrophe. A search for
  the word "re" still works. Scores of texts with contractions change. The index
  file format is now version 5.
- **A folder that cannot be listed is reported**, like a file that cannot be read:
  a warning, an entry in `skipped` and exit code 3. Its documents used to vanish
  from the index with exit code 0 and no word.
- `status` says how many of the removed files are only unreadable, because the
  update it advises drops them from the index.

### Fixed

- **`--hybrid` no longer uses vectors of other text.** After `index` with another
  `--jsonl-text-field` and without `--embedder`, the old vectors were used although
  they belonged to the old field. `index` now warns, and `--hybrid` stops with
  exit code 2 until the vectors are updated.
- **`cited` in `ask --json` lists only the passages that were quoted.** A mark
  such as `[2]` inside a quoted sentence was taken for a citation by the offline
  answerer. Nothing changes for `--llm anthropic`.

## 0.6.0 - 2026-12-31

`index --json` has a new key, `notes`.

### Security

- **Hidden text of an HTML page is no longer indexed**: elements with the
  `hidden` attribute or an inline `display: none`. It could be found, and reach
  the model, although a reader of the page never sees it. Text hidden in other
  ways, such as by a style sheet, is still indexed. The first `index` run after
  the upgrade reads the HTML files again; until then an existing index keeps
  the hidden text.

### Fixed

- **The character set an HTML page declares is honoured** when the file is not
  valid UTF-8. The accents of a `windows-1252` page used to be lost, so
  `résumé` was not found in it. UTF-16 with a byte order mark is read as well.
- **An HTML file without visible text is named in a warning.** It used to be
  left out without a word.

### Added

- `index --json` and `index_documents()` list files that were read but have no
  text to index under `notes`: `.jsonl` files with records without the chosen
  fields, which only a warning mentioned, and HTML files without visible text.

## 0.5.1 - 2026-12-31

### Fixed

- **Updating an index no longer drops its JSON Lines records.** After
  `index docs --jsonl-text-field summary`, the update `status` advises,
  `docuquery index docs`, went back to the field `text`, removed every record
  without one and ended with exit code 0. The fields stored in the index are
  now used unless others are given, also with `--rebuild`, and the run says so.
  The same goes for `index_documents()`, whose `jsonl_text_fields` and
  `jsonl_title_field` now default to `None`. To go back to the defaults, give
  `--jsonl-text-field text --jsonl-title-field title`.
- **The update command that `status` and the vectors warning print names the
  index** when it is not in the default place. Without `--index PATH` the
  command wrote a second index and left the old one out of date.

## 0.5.0 - 2026-12-31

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

## 0.4.0 - 2026-12-29

Nothing changes for an installation without extras and without the new
options, apart from the three items under "Changed". The index file format is
still version 4, so indexes written by 0.3.0 keep working.

### Added

- **A documented machine contract.** `docs/integration.md` lists the JSON
  object each command prints with `--json`, with real output, and the exit
  codes. Every object now has `schema_version` (1). These shapes and codes do
  not change inside 0.4.x.
- `index --json`.
- `search --json`, `ask --json` and `eval --json` have a `mode` (`bm25` or
  `hybrid`). `ask --json` also has `usage` (the token counts of
  `--llm anthropic`, else null) and `cited`, the sources whose number the
  answer cites.
- Three Python functions that return the same objects as the commands:
  `from docuquery import index_documents, search_documents, answer_question`.
- **A base URL for the Claude adapter.** `ask --base-url URL`, or the
  `ANTHROPIC_BASE_URL` environment variable, sends the Messages API request to
  another server that speaks the same format, such as a local gateway. The key
  is sent to that address only.
- **Hybrid search, off by default.** `index --embedder NAME` stores an
  embedding vector for every chunk in `index.vectors.json` beside the index,
  and `--hybrid` on `search`, `ask` and `eval` combines the BM25 ranking and
  the vector ranking by weighted reciprocal rank fusion (`--hybrid-weight`,
  default 0.5; `--min-similarity`). Two embedders are built in:
  `http:<model>` for any OpenAI-compatible `/v1/embeddings` server
  (`--embeddings-url` or `DOCUQUERY_EMBEDDINGS_URL`, optional
  `DOCUQUERY_EMBEDDINGS_API_KEY`), using only the standard library, and
  `sentence-transformers:<model>` with the new optional `embeddings` extra.
  Vectors are tied to the embedder's name, the vector length and the index
  they were made for; anything that does not fit is an error that names the
  command to rebuild them. **The retrieval quality of this mode has not been
  measured**: the tests use a fake embedder, because the suite may not
  download a model. `docs/evaluation.md` has a one-line command to measure
  your own embedder.
- A "Stability" section in the README.

### Changed

- **`index` exits with 3, not 0, when it wrote the index but had to leave a
  file out** (a file that cannot be read, or a link that leads out of the
  folder). The warning on stderr is unchanged. Scripts that treat any non-zero
  exit code as a failure will now stop on such a folder.
- **`--json` output is ASCII-only when stdout is not UTF-8.** Before, a
  character the console's encoding could represent was written in that
  encoding, so a program reading a pipe on Windows received, for example,
  Windows-1252 bytes where it expected UTF-8. Non-ASCII characters are now
  written as JSON escapes unless stdout is UTF-8. The decoded JSON is the same.
- With `--llm anthropic`, an HTTP redirect from the API address is no longer
  followed; the request fails instead. Following it could carry the key to an
  address that was not configured.
- The `dev` extra installs the `anthropic` SDK, for the base URL tests.

### Fixed

- An API key that a server repeats in an error message is replaced by `***`
  before the message is printed.

## 0.3.0 - 2026-12-29

Indexes written by 0.2.0 are rebuilt the first time `docuquery index` runs,
because the index format changed (see "Changed").

### Added

- A harder evaluation set: 20 synthetic documents in `examples/handbook` and 73
  labelled questions in `examples/eval/handbook.jsonl`, with the results in the
  README and in `docs/evaluation.md`.
- `docuquery eval` reports recall@1 and recall@3 next to recall@k.
- `docuquery eval` accepts questions without an answer (`"sources": []`). They
  pass when nothing is retrieved and are counted on their own line.
- `docuquery eval` reports scores per `kind` when the question file has one.
- `eval --min-score`.
- `eval` warns when an expected source is not in the index.
- More plurals meet their singular: "statuses", "viruses", "buses", "houses",
  and the irregular "indices", "matrices", "vertices", "appendices",
  "analyses", "criteria" and "children".
- `docs/tutorial.md`, `docs/reference.md`, `docs/evaluation.md`,
  `docs/troubleshooting.md`, `SECURITY.md` and `CONTRIBUTING.md`.
- Releases with a wheel and a source archive on the GitHub Releases page.
- Property-based tests (`hypothesis`, in the `dev` extra).

### Changed

- The index file format is now version 4. Each chunk stores which of its lines
  are fenced code or front matter.
- **Search results can differ from 0.2.0** for the plurals listed above. Words
  that end in "-use" are stored without the "e" ("house" as `hous`).
- **Extractive answers can differ from 0.2.0.** Lines of code are never quoted,
  also from a chunk in the middle of a long code block, and neither are lines
  of YAML front matter. Prose after a code block that began in an earlier chunk
  is now quoted; before, it could be mistaken for code.
- `eval` text output has more lines (recall@1, recall@3), and `eval --json` has
  the new fields `answerable`, `recall_at` and `no_answer`. Recall and MRR are
  means over the questions that have an answer.
- `ask --max-tokens 0` and a `--timeout` that is not a positive number are
  usage errors with exit code 2, also without `--llm anthropic`. Before, the
  exit code was 1, and the extractive answerer ignored the values.
- The README is shorter; the details moved to `docs/`.

### Fixed

- A chunk that started inside a fenced code block was judged by a guess from
  its own text. Chunks from the middle of a block were quoted as sentences, and
  prose after an unnamed block was dropped.
- A question file line containing U+2028, U+2029 or U+0085 inside a string was
  split there and rejected as invalid JSON.
- A BM25 `k1` close to the largest float gave infinite scores (found by a
  property test; only reachable through the Python interface or a hand-edited
  index file).
- On Windows, two `index` error messages showed the folder with backslashes
  where every other message uses `/`.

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
