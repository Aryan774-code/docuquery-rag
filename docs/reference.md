# Reference

Every command, option, setting and exit code of docuquery 0.3.0, followed by
the rules for chunks, terms and scores. A test fails when a command line
option exists that this page does not mention.

```
docuquery [--version] <command> [options]
python -m docuquery ...            (the same program)
```

`--version` prints the version and exits. `-h` or `--help` after any command
prints its options.

## Commands

### `docuquery index <directory>`

Chunks and indexes every `.txt` and `.md` file under `directory`, including
subfolders. Hidden files and folders (names starting with a dot) are skipped.
Running it again updates the index: files whose SHA-256 is unchanged keep their
stored chunks, new and changed files are chunked, deleted files are dropped.

| Option | Default | Meaning |
| --- | --- | --- |
| `directory` | required | Folder containing the documents. |
| `--index PATH` | `.docuquery/index.json` | Where to write the index. |
| `--chunk-size N` | `120` | Maximum words per chunk. |
| `--overlap N` | `30` | Maximum words shared by neighbouring chunks. Must be less than `--chunk-size`. |
| `--rebuild` | off | Chunk every file again instead of reusing unchanged ones. |
| `--force` | off | Replace the file at `--index` even if it is not a docuquery index. |

- Stored chunks are reused only if the existing index has the same
  `--chunk-size` and `--overlap` and the same index format. Otherwise all files
  are chunked again and the reason is printed.
- The index is written to a temporary file and moved into place, so an
  interrupted run leaves the old index intact.
- `--index` may not be a `.txt` or `.md` path inside `directory`.
- A file that cannot be read, or a symbolic link that leads outside
  `directory`, is left out with a warning. A file that is not valid UTF-8 is
  indexed with the invalid bytes replaced, also with a warning.

### `docuquery status [directory]`

Hashes the documents again and lists the files that were changed, added or
removed since the index was built. Writes nothing.

| Option | Default | Meaning |
| --- | --- | --- |
| `directory` | the folder given to `index` | Folder to compare with. |
| `--index PATH` | `.docuquery/index.json` | Index file to read. |
| `--json` | off | Print the result as JSON: `index`, `root`, `built_at`, `stale`, `changed`, `added`, `removed`, `unchanged` (a count) and `skipped`. |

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
| `--json` | off | Print the result as JSON. Each result has `rank`, `score`, `citation`, `chunk_id`, `source`, `start_line`, `end_line`, `heading` and the full `text`. |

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
| `--json` | off | Print the result as JSON: `question`, `answer`, `client`, `truncated`, `stop_reason` and `sources` (as for `search`). |

`--max-tokens` and `--timeout` must be positive. They are checked even when
the extractive answerer is used, which ignores them.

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
| `--json` | off | Print the result as JSON: `top_k`, `questions`, `answerable`, `recall_at_k`, `recall_at`, `mrr`, `no_answer`, `by_kind` (if the file has kinds) and `results`. |

An expected source that is not in the index gets a warning, because it can
never be retrieved; this is usually a typing mistake in the question file.

## Exit codes

| Command | 0 | 1 | 2 |
| --- | --- | --- | --- |
| `index` | Index written. | No `.txt` or `.md` content found; an existing index is left unchanged. | Bad option value, folder missing, `--index` refused, or the file could not be written. |
| `status` | The index is current. | The index is out of date. | The index or the folder could not be read. |
| `search` | Always, also with no results. | | Bad option value, or the index could not be read. |
| `ask` | An answer was printed, also "no passage matches" and a cut-off reply. | The answerer failed: no API key, SDK not installed, bad `DOCUQUERY_TIMEOUT`, request error, refusal, or an empty reply. | Bad option value, or the index could not be read. |
| `eval` | The scores were printed, whatever they are. | | Bad option value, or the index or the question file could not be read. |

An unknown command or option is reported by the argument parser, which also
exits with 2.

## Settings

There is no configuration file. Three environment variables are read, all only
for `--llm anthropic`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | none | The API key. If it is missing the command stops with an error; no other credential is tried. |
| `DOCUQUERY_MODEL` | `claude-sonnet-5-6` | The model to ask. |
| `DOCUQUERY_TIMEOUT` | `120` | Seconds to wait for the reply. `--timeout` takes precedence. |

## Output

- Results go to stdout. Errors (`error: ...`), warnings (`warning: ...`) and
  the token usage of `--llm anthropic` go to stderr.
- In text output, control characters from documents, file names and the query
  are shown as escapes such as `\x1b`, so a document cannot change terminal
  colours, move the cursor or set the window title. `--json` output contains
  the text unchanged, in JSON's own escaping.
- Characters the console cannot encode are replaced in text output and written
  as JSON escapes with `--json`.

## Using Claude for the answer

```bash
pip install -e ".[anthropic]"
# set ANTHROPIC_API_KEY in your environment first
docuquery ask "How long does a rollback take?" --llm anthropic
```

- Each question is one Messages API request. The token usage reported by the
  API is printed to stderr after the answer.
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

## How documents become chunks and terms

### Files

Files are read as UTF-8. A byte order mark is dropped and `\r\n` and `\r` line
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

### Terms

Words are runs of letters and digits. They are case-folded (so "STRASSE" and
"straße" match), stopwords are dropped, and plural endings are folded: `-s`,
`-es` after `ch`, `sh`, `ss`, `x` and `us` ("statuses"), and `-ies`. To make
both forms meet, some singular endings are trimmed as well, so an index term is
not always a word: "queries" and "query" are both stored as `queri`, "caches"
and "cache" as `cach`, "houses" and "house" as `hous`. Seven irregular plurals
are looked up: analyses, appendices, children, criteria, indices, matrices and
vertices. Verb forms and other irregular plurals are not folded.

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
with the number of its source. Headings, sentences shorter than four words,
sentences that are themselves questions, and lines of code or front matter in
Markdown files are never returned.

### The index file

One JSON file with `format_version` (4 in this version), the folder, the chunk
settings, the time it was built, the SHA-256 of every file, the chunks and the
BM25 postings. A file with another format version, missing fields or
impossible values (a chunk path that leaves the folder, a negative line
number, `k1: NaN`) is refused.

## Python interface

The modules can be used directly. The main entry points:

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
take the place of `ExtractiveClient`.
