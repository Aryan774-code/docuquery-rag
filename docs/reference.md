# Reference

Every command, option, setting and exit code of docuquery 0.10.0, followed by
the rules for chunks, terms and scores. The JSON output and the exit codes are
a contract for other programs; [integration.md](integration.md) has every key. A test fails when a command line
option exists that this page does not mention.

```
docuquery [--version] <command> [options]
python -m docuquery ...            (the same program)
```

`--version` prints the version and exits. `-h` or `--help` after any command
prints its options.

## Commands

### `docuquery index <directory>`

Chunks and indexes every `.txt`, `.md`, `.html`, `.htm`, `.rst` and `.jsonl` file
under `directory`, including subfolders. [features/formats.md](features/formats.md)
says how the last four are read. Hidden files and folders (names starting with a dot) are skipped.
Running it again updates the index: files whose SHA-256 is unchanged keep their
stored chunks, new and changed files are chunked, deleted files are dropped.

| Option | Default | Meaning |
| --- | --- | --- |
| `directory` | required | Folder containing the documents. |
| `--index PATH` | `.docuquery/index.json` | Where to write the index. |
| `--chunk-size N` | as in the existing index, else `120` | Maximum words per chunk. |
| `--overlap N` | as in the existing index, else `30` | Maximum words shared by neighbouring chunks. Must be less than `--chunk-size`. |
| `--rebuild` | off | Chunk every file again instead of reusing unchanged ones. |
| `--force` | off | Replace the file at `--index` even if it is not a docuquery index. |
| `--jsonl-text-field FIELD` | as in the existing index, else `text` | Field of a `.jsonl` record to index as its text, as a key or a dotted path. Can be given more than once. |
| `--jsonl-title-field FIELD` | as in the existing index, else `title` | Field of a `.jsonl` record to use as the heading of its chunks. `''` for none. |
| `--embedder NAME` | none | Also store embedding vectors for hybrid search: `http:<model>` or `sentence-transformers:<model>`. See [Hybrid search](#hybrid-search). |
| `--embeddings-url URL` | `DOCUQUERY_EMBEDDINGS_URL` | Address of the OpenAI-compatible embeddings server, for an `http:` embedder. |
| `--json` | off | Print the result as JSON; progress lines then go to stderr. |

- Stored chunks are reused only if the existing index has the same
  `--chunk-size` and `--overlap` and the same index format. Otherwise all files
  are chunked again and the reason is printed.
- With neither `--chunk-size` nor `--overlap`, both values of the existing index
  are kept, also with `--rebuild` and when the index is from another version. A
  line of the output names them if they are not 120 and 30. If only one of the two
  is given, the other one is 120 or 30, not the stored value.
- The index is written to a temporary file and moved into place, so an
  interrupted run leaves the old index intact.
- `--index` may not be a path inside `directory` that ends like a document
  (`.txt`, `.md`, `.html`, `.htm`, `.rst` or `.jsonl`).
- A run with other `--jsonl-` fields than the index was built with chunks the
  `.jsonl` files again. The fields are remembered: an option that is not given
  keeps the value stored in the index, also with `--rebuild`.
- Symbolic links to folders are not followed. A Windows junction to a folder that
  is indexed anyway, or that contains it, is passed over, so no file is indexed
  twice and there is no loop. A junction is followed if nothing else leads to its
  target, for example a hidden folder in `directory`.
- A file that cannot be read, a folder that cannot be listed, or a link or junction
  that leads outside `directory`, is left out with a warning. A junction to a folder
  outside gets one warning, and that folder is not listed. What an existing
  index held of it is dropped. A file that is not valid UTF-8 is
  indexed with the invalid bytes replaced, also with a warning; an HTML file is
  first tried in the character set it declares. An HTML file without visible
  text gets a warning too. When a file
  was left out the index is still written and the exit code is 3. The same
  goes for a line of a `.jsonl` file that is not a JSON object.

### `docuquery status [directory]`

Hashes the documents again and lists the files that were changed, added or
removed since the index was built. Writes nothing. Files that cannot be read now,
or are in a folder that cannot be listed, count as removed, with a warning: the
next `index` run would drop them.

| Option | Default | Meaning |
| --- | --- | --- |
| `directory` | the folder given to `index` | Folder to compare with. |
| `--index PATH` | `.docuquery/index.json` | Index file to read. |
| `--json` | off | Print the result as JSON: `schema_version`, `index`, `root`, `built_at`, `stale`, `changed`, `added`, `removed`, `unchanged` (a count) and `skipped`. |

The folder stored in the index is the one given to `index`, as it was typed.
If that was a relative path, run `status` from the same place or pass the
folder.

### `docuquery search <query>`

Prints the best-matching chunks with their scores, line ranges and headings,
best first. Does not answer.

| Option | Default | Meaning |
| --- | --- | --- |
| `query` | required | Words to search for. |
| `--index PATH` | `.docuquery/index.json` | Index file to read. |
| `--top-k N` | `4` | Number of chunks to retrieve. |
| `--source GLOB` | all files | Only use chunks from files matching this pattern. Can be given more than once. |
| `--min-score SCORE` | none | Leave out chunks with a lower BM25 score. |
| `--hybrid` | off | Combine BM25 with the stored embedding vectors. See [Hybrid search](#hybrid-search). |
| `--hybrid-weight W` | `0.5` | With `--hybrid`: the share of the vector ranking in the combined rank, 0 to 1. |
| `--min-similarity COSINE` | none | With `--hybrid`: leave chunks with a lower cosine similarity out of the vector ranking. |
| `--embedder NAME` | the one the vectors were made with | With `--hybrid`: the embedder to use. Another name than the stored one is an error. |
| `--embeddings-url URL` | `DOCUQUERY_EMBEDDINGS_URL` | With `--hybrid`: address of the embeddings server, for an `http:` embedder. |
| `--json` | off | Print the result as JSON: `schema_version`, `query`, `mode` and `results`. Each result has `rank`, `score`, `citation`, `chunk_id`, `source`, `start_line`, `end_line`, `heading` and the full `text`. |

- `--source` patterns are matched against the file's path inside the document
  folder, with `/` between folders, on every platform. `*` also matches `/`,
  so `guides/*` covers subfolders. Letter case matters.
- `--source` and `--min-score` are applied before `--top-k`.
- Scores depend on the documents and the query. Pick a `--min-score` by
  looking at `search` output first.

### `docuquery ask <question>`

Retrieves chunks as `search` does and prints an answer with its sources. When
nothing is retrieved, no answerer is called and the answer is
"No indexed passage matches the question."

| Option | Default | Meaning |
| --- | --- | --- |
| `question` | required | The question to answer. |
| `--index PATH` | `.docuquery/index.json` | Index file to read. |
| `--top-k N` | `4` | Number of chunks to retrieve. |
| `--source GLOB` | all files | As for `search`. |
| `--min-score SCORE` | none | As for `search`. |
| `--llm NAME` | `extractive` | `extractive` (offline) or `anthropic`. |
| `--max-tokens N` | `4096` | Longest reply to accept from `--llm anthropic`. |
| `--timeout SECONDS` | `DOCUQUERY_TIMEOUT`, or 120 | How long to wait for `--llm anthropic`. |
| `--base-url URL` | `ANTHROPIC_BASE_URL`, or Anthropic's own | Address of the Messages API server for `--llm anthropic`, such as a local gateway. |
| `--hybrid` | off | Combine BM25 with the stored embedding vectors. As for `search`. |
| `--hybrid-weight W` | `0.5` | With `--hybrid`: the share of the vector ranking in the combined rank, 0 to 1. |
| `--min-similarity COSINE` | none | With `--hybrid`: leave chunks with a lower cosine similarity out of the vector ranking. |
| `--embedder NAME` | the one the vectors were made with | With `--hybrid`: the embedder to use. Another name than the stored one is an error. |
| `--embeddings-url URL` | `DOCUQUERY_EMBEDDINGS_URL` | With `--hybrid`: address of the embeddings server, for an `http:` embedder. |
| `--json` | off | Print the result as JSON: `schema_version`, `question`, `answer`, `client`, `truncated`, `stop_reason`, `usage`, `mode`, `sources` (as for `search`) and `cited` (the sources the answer cites). |

`--max-tokens` and `--timeout` must be positive and `--base-url` must be an
`http://` or `https://` address. They are checked even when the extractive
answerer is used, which ignores them.

### `docuquery eval <questions>`

Searches the index for every question in a JSON Lines file and reports how
often the expected files are retrieved. No answer is generated and no model is
called. See [evaluation.md](evaluation.md) for the file format and the
measures.

| Option | Default | Meaning |
| --- | --- | --- |
| `questions` | required | JSON Lines file with a `question` and its expected `sources` per line. |
| `--index PATH` | `.docuquery/index.json` | Index file to read. |
| `--top-k N` | `4` | Number of chunks to retrieve per question. |
| `--min-score SCORE` | none | Leave out chunks with a lower BM25 score. |
| `--hybrid` | off | Combine BM25 with the stored embedding vectors. This is how to measure an embedder on your own questions. |
| `--hybrid-weight W` | `0.5` | With `--hybrid`: the share of the vector ranking in the combined rank, 0 to 1. |
| `--min-similarity COSINE` | none | With `--hybrid`: leave chunks with a lower cosine similarity out of the vector ranking. |
| `--embedder NAME` | the one the vectors were made with | With `--hybrid`: the embedder to use. Another name than the stored one is an error. |
| `--embeddings-url URL` | `DOCUQUERY_EMBEDDINGS_URL` | With `--hybrid`: address of the embeddings server, for an `http:` embedder. |
| `--json` | off | Print the result as JSON: `schema_version`, `mode`, `top_k`, `questions`, `answerable`, `recall_at_k`, `recall_at`, `mrr`, `no_answer`, `by_kind` (if the file has kinds) and `results`. |

An expected source that is not in the index gets a warning, because it can
never be retrieved; this is usually a typing mistake in the question file.

## Exit codes

| Command | 0 | 1 | 2 | 3 |
| --- | --- | --- | --- | --- |
| `index` | Index written. | No content found in any supported file, or the embedder failed; nothing is written and an existing index is left unchanged. | Bad option value, folder missing, `--index` refused, or the file could not be written. | Index written, but at least one file was left out (unreadable, in a folder that cannot be listed, or a link out of the folder), or a `.jsonl` line that is not a JSON object. |
| `status` | The index is current. | The index is out of date. | The index or the folder could not be read. | |
| `search` | Always, also with no results. | With `--hybrid`: the embeddings server failed. | Bad option value, the index could not be read, or `--hybrid` without vectors that fit. | |
| `ask` | An answer was printed, also "no passage matches" and a cut-off reply. | The answerer failed: no API key, SDK not installed, bad `DOCUQUERY_TIMEOUT` or `ANTHROPIC_BASE_URL`, request error, refusal, or an empty reply. With `--hybrid`: the embeddings server failed. | Bad option value, the index could not be read, or `--hybrid` without vectors that fit. | |
| `eval` | The scores were printed, whatever they are. | With `--hybrid`: the embeddings server failed. | Bad option value, the index or the question file could not be read, or `--hybrid` without vectors that fit. | |

An unknown command or option is reported by the argument parser, which also
exits with 2. In short: 0 success, 1 the command ran and the outcome is
negative, 2 bad usage or bad input, 3 a partial result.

## Settings

There is no configuration file. Six environment variables are read. Four are
only for `--llm anthropic`, two only for an `http:` embedder:

| Variable | Default | Meaning |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | none | The API key. If it is missing the command stops with an error; no other credential is tried. |
| `ANTHROPIC_BASE_URL` | Anthropic's own address | Where the Messages API request is sent. `--base-url` takes precedence. The key goes to this address only. |
| `DOCUQUERY_MODEL` | `claude-sonnet-5-6` | The model to ask. |
| `DOCUQUERY_TIMEOUT` | `120` | Seconds to wait for the reply. `--timeout` takes precedence. |
| `DOCUQUERY_EMBEDDINGS_URL` | none | Address of the OpenAI-compatible embeddings server. `--embeddings-url` takes precedence. It is only used when `--embedder` or `--hybrid` is given. |
| `DOCUQUERY_EMBEDDINGS_API_KEY` | none | Sent to the embeddings server as `Authorization: Bearer`, if set. A local server such as Ollama needs none. |

## Output

- Results go to stdout. Errors (`error: ...`), warnings (`warning: ...`) and
  the token usage of `--llm anthropic` go to stderr.
- In text output, control characters from documents, file names and the query
  are shown as escapes such as `\x1b`, so a document cannot change terminal
  colours, move the cursor or set the window title. `--json` output contains
  the text unchanged, in JSON's own escaping.
- With `--json`, stdout carries one JSON object and nothing else, and nothing
  at all when the command fails.
- Characters the console cannot encode are replaced in text output. `--json`
  output is UTF-8 when stdout is UTF-8; with any other encoding all non-ASCII
  characters are written as JSON escapes.

## Using Claude for the answer

```bash
pip install -e ".[anthropic]"
# set ANTHROPIC_API_KEY in your environment first
docuquery ask "How long does a rollback take?" --llm anthropic
```

- Each question is one Messages API request. The token usage reported by the
  API is printed to stderr after the answer and is in the `--json` output.
- The request goes to `--base-url`, then `ANTHROPIC_BASE_URL`, then the SDK's
  default address. Any server that speaks the Messages format works, such as a
  local gateway. The key is sent to that address only; a redirect is not
  followed and fails the request. A key that a server echoes back in an error
  is replaced by `***` before the error is printed.
- Retrieval still happens locally. Only the question and the retrieved chunks,
  with their file names, line ranges and headings, are sent.
- Each chunk is sent inside its own tag, and the tag names carry a random
  marker that is new for every request. The instructions tell the model that
  text inside those tags is data and that only tags with the marker are real,
  so a document cannot close its tag early or pass off its own text as another
  source or as the question. This makes such tricks harder; it does not make
  the model's answer trustworthy when the documents themselves are hostile.
- If the reply reaches `--max-tokens` before it is finished, the partial answer
  is still printed, a warning goes to stderr, and `--json` output has
  `"truncated": true` and `"stop_reason": "max_tokens"`.

## Hybrid search

Off by default. BM25 only finds passages that share a word with the query. A
hybrid search also ranks every chunk by the similarity of its embedding vector
to the query's and combines the two rankings.

```bash
# vectors from any OpenAI-compatible server, for example Ollama on this machine
docuquery index docs --embedder http:nomic-embed-text --embeddings-url http://127.0.0.1:11434
docuquery search "can I undo a release" --hybrid --embeddings-url http://127.0.0.1:11434
```

- **Embedders.** `http:<model>` sends `POST /v1/embeddings` with
  `{"model": ..., "input": [texts]}` to the address in `--embeddings-url`, in
  batches of 32, using only the standard library. The address may be the
  server (`http://127.0.0.1:11434`), its `/v1` path or the full
  `/v1/embeddings` path. `sentence-transformers:<model>` runs a model on this
  machine through the `sentence-transformers` package, which is not installed
  by default: `pip install "docuquery-rag[embeddings]"`. That package downloads
  the model the first time it is named; docuquery downloads nothing itself.
- **What is embedded.** Each chunk's heading path and text, and the query as
  typed. No prefix such as `query:` is added.
- **Where vectors live.** In `index.vectors.json` beside the index
  (`.docuquery/index.vectors.json` by default), with the embedder's name, the
  vector length and a fingerprint of the index. The key and the address are
  not stored. Running `index --embedder` again only embeds chunks whose text
  changed; `--rebuild` embeds all of them.
- **Mismatches are errors, never silent.** `--hybrid` stops with exit code 2
  when there are no vectors, when they were made by another embedder than the
  one named, or when the index was rebuilt after them (`index` without
  `--embedder` warns when it leaves vectors behind that no longer fit). A
  query vector of another length than the stored ones stops with exit code 1.
  Each message names the command that makes fitting vectors.
- **Ranking.** Reciprocal rank fusion with a weight `w` (`--hybrid-weight`,
  default 0.5) and `K = 60`:

  ```
  score = (1 - w) * (K + 1) / (K + bm25_rank) + w * (K + 1) / (K + vector_rank)
  ```

  A missing rank adds nothing. The factor `K + 1` only scales the score so
  that a chunk that is first in both rankings scores 1. `w = 0` gives the BM25
  order and `w = 1` the vector order.
- **Filters.** `--source` applies to both rankings. `--min-score` removes
  chunks from the BM25 ranking only, `--min-similarity` from the vector
  ranking only.
- **Every chunk has a vector rank.** Unless `--min-similarity` is given, a
  hybrid search returns `--top-k` chunks for any query, also one the documents
  have nothing to say about.
- **Cost.** One request to the embedder per query, and one pass over all
  vectors in plain Python. Fine for a few thousand chunks.
- **Not measured.** See [evaluation.md](evaluation.md#hybrid-search): the test
  suite only uses a fake embedder, so there is no quality number for this mode.

## How documents become chunks and terms

### Files

Files are read as UTF-8, or, for an HTML file that is not valid UTF-8, in the
[character set it declares](features/formats.md#html). A byte order mark is dropped and `\r\n` and `\r` line
endings are treated as `\n`, so line numbers are the same on every platform.

### Chunks

- In `.md` files a chunk never crosses a heading. Headings without text of
  their own stay with the section below them. A `#` inside a fenced code block
  or YAML front matter is not a heading. `.txt` files have no headings.
- Inside a section, chunks end between paragraphs if possible, otherwise
  between sentences. Only a sentence that is longer than the chunk size is cut
  in the middle, into word windows.
- Neighbouring chunks of one section share up to `--overlap` words, rounded
  down to whole sentences. The overlap shrinks when that lets the next
  paragraph fit whole.
- Each chunk stores its heading path, such as `Deployment guide > Rollback`.
  Heading words missing from the chunk's own text are indexed with it, so the
  second half of a long section can still be found by the section's title.
- The text of a chunk is an exact copy of the cited lines, apart from words
  before its start on the first line and after its end on the last line.
- Each chunk of a `.md` file stores which of its lines are fenced code or front
  matter. This is taken from the whole document, so it is right for a chunk
  that starts in the middle of a long code block and shows no fence at all.
- A code fence may be indented by up to three spaces, counted from the text of the list
  item it stands in. A block in a list that is never closed ends with the list.

### Terms

Words are runs of letters and digits. A soft hyphen, a word joiner or a zero-width
no-break space inside a word is ignored, so "co&shy;operate" in a page is found as
"cooperate". A zero-width space ends a word, as it does in Thai and Khmer. Words are case-folded (so "STRASSE" and
"straße" match), stopwords are dropped, and plural endings are folded: `-s`,
`-es` after `ch`, `sh`, `ss`, `x` and `us` ("statuses"), and `-ies`. To make
both forms meet, some singular endings are trimmed as well, so an index term is
not always a word: "queries" and "query" are both stored as `queri`, "caches"
and "cache" as `cach`, "houses" and "house" as `hous`. Seven irregular plurals
are looked up: analyses, appendices, children, criteria, indices, matrices and
vertices. A contraction, with a straight or a curly apostrophe, counts as its
first word, which is a stopword in most cases: "I've" is "i", "isn't" is "is" and
"won't" is "will". The words "re" and "ve" on their own are searched as usual.
Verb forms and other irregular plurals are not folded.

### Scores

Okapi BM25 with `k1 = 1.5` and `b = 0.75`:

```
idf(t)      = ln(1 + (N - df(t) + 0.5) / (df(t) + 0.5))
score(t, d) = idf(t) * tf(t, d) * (k1 + 1) / (tf(t, d) + k1 * (1 - b + b * len(d) / avgdl))
```

A chunk's score is the sum over the distinct terms of the query. Ties are
broken by the order of the chunks in the index.

### The extractive answerer

It splits the retrieved chunks into sentences with the same rules the chunker
uses, so "Dr. Smith" and "e.g." do not end one. Each sentence is scored by the
share of distinct question terms it contains, plus a small bonus for coming
from a higher-ranked chunk. The best three are returned verbatim, each tagged
with the number of its source. Headings (in every format that has them; a `.txt`
file has none), sentences shorter than four words (but a shorter table row is, if one of
its cells has a word of the question),
sentences that are themselves questions (also in bold, in quotes or as a link), and
lines of code or front matter in
Markdown files are never returned. If nothing else matches, the answer is "No
sentence in the retrieved passages matches the question."

What counts as one sentence besides prose:

- **A list item.** Inside a paragraph a number starts an item only if it is 1 or goes on
  a list, as in Markdown. In "the flood of" and "1987. It was" on the next line, 1987 is
  a year and no place to end a chunk. The number of an item is not quoted, unless
  it has four digits or more, as in "1998. The hall opens." A line that starts with `- ` is always an item, also if the dash was a pause.
- **A row of a table.** It is quoted whole, on one line. Each cell gets the name of its
  column, which is the one change to the words of a document:
  `Plan: Plus tier | Storage: 50 GB`. This is also so if the header of the table is in an
  earlier chunk. Names count for the match,
  but not for a row if another row of the table matches the same words and more in its cells.
  The header is not returned. In HTML the names come from the last row above that has only
  `<th>` cells. A row is quoted as it is written, without names and pipes, if there is no
  such row, if it has another number of cells, or if a `colspan` or `rowspan` leaves open
  whose name is whose. A term of a `<dl>` is quoted together with its description. Simple tables of reStructuredText (columns
  under `=====`) are read as prose.
- **Lines of a block quote** belong together until an empty line, with or without `>`,
  also when a chunk begins in the middle of one of them.
  Outside Markdown, a `>` before a number that goes on from an unfinished line, such as
  "the reading is" and "> 39 degrees", means "more than".

### The index file

One JSON file with `format_version` (8 in this version), the folder, the chunk
settings, the time it was built, the SHA-256 of every file, the chunks and the
BM25 postings. A file with another format version, missing fields or
impossible values (a chunk path that leaves the folder, a negative line
number, `k1: NaN`) is refused. Each chunk also stores what its text does not show, for
the extractive answerer: how many `>` of a block quote stand before its first word
(`quote_depth`), the names of the columns of a table that began before it
(`table_columns`, and `table_cell` if it begins inside a row), the lines that begin a
numbered list item (`item_lines`) and the rows of HTML tables (`html_rows`). Version
0.10.0 raised the format for the last four. The texts of the chunks did not change, so
vectors are reused. The vectors of a hybrid search are a second file with its own `vectors_format`
(1 in this version).

## Python interface

Three functions return what the commands print with `--json`; they are
described in [integration.md](integration.md#from-python):

```python
from docuquery import answer_question, index_documents, search_documents
```

The modules underneath can be used directly as well:

```python
from pathlib import Path
from docuquery.index import DocIndex, build_index
from docuquery.llm import ExtractiveClient
from docuquery.qa import ask

index = build_index(Path("examples/docs"))
index.save(Path("index.json"))
index = DocIndex.load(Path("index.json"))
hits = index.search("staging access", top_k=2, sources=["deploy*"])
answer = ask(index, "Where are the logs stored?", ExtractiveClient())
```

Any object with a `name` and an `answer(question, contexts) -> str` method can
take the place of `ExtractiveClient`, and any object with a `name` and an
`embed(texts) -> list of vectors` method can be an embedder
(`docuquery.embeddings.build_vectors` and `hybrid_search`).
