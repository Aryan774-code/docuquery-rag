# docuquery-rag

A small command line tool that answers questions from a folder of `.txt` and
`.md` files. It splits the files into chunks along headings, paragraphs and
sentences, ranks the chunks with
a BM25 retriever written from scratch, and prints an answer together with the
source passages it came from.

It runs fully offline by default and has no runtime dependencies outside the
Python standard library. An optional adapter can send the retrieved passages to
Claude through the official `anthropic` SDK.

## Why

Most retrieval-augmented generation examples start with an embedding model, a
vector database and an API key. I wanted to understand the retrieval half on
its own terms first: what a chunk is, how BM25 actually scores one, and how far
plain lexical retrieval gets before a language model is involved. This project
is the result. It is small enough to read in one sitting.

## How it works

```
 folder of .txt/.md
        |
        v
  structure.py    headings, paragraphs and sentences
        |
        v
  chunking.py     chunks with overlap, line numbers kept for citations
        |
        v
  text.py         case folding, stopword removal, plural folding
        |
        v
  bm25.py         inverted index + Okapi BM25 scoring
        |
        v
  index.py        chunks + postings + file hashes saved as one JSON file
        |
        v            question
  qa.py  <--------------+
        |   top-k chunks
        v
  llm.py          LLMClient protocol
                    - ExtractiveClient (default, offline)
                    - AnthropicClient  (optional)
        |
        v
  cli.py          answer + cited sources
```

| Module | Responsibility |
| --- | --- |
| `structure.py` | Finds the headings, paragraphs and sentences where a document can be cut. |
| `chunking.py` | Finds and decodes supported files and packs each into chunks of at most N words. Records the 1-based line range and the heading path of every chunk. |
| `text.py` | Tokenizer, stopword list, a plural-only suffix stripper and a sentence splitter that uses the chunker's rules. |
| `bm25.py` | `BM25Index`: postings lists, document lengths, idf and scoring. No third-party code. |
| `index.py` | `DocIndex`: builds or updates the index, searches it, and saves or loads it as JSON. |
| `llm.py` | The `LLMClient` protocol and its two implementations. |
| `qa.py` | Retrieve, then answer. Skips the client entirely when nothing is retrieved. |
| `evaluate.py` | Recall@k and MRR for a file of questions with known sources. |
| `cli.py` | The `docuquery` command. |

### Chunks

- In `.md` files a chunk never crosses a heading. Headings without text of their
  own stay with the section below them. A `#` inside a fenced code block or YAML
  front matter is not a heading. `.txt` files have no headings.
- Inside a section, chunks end between paragraphs if possible, otherwise between
  sentences. Only a sentence that is longer than the chunk size is cut in the
  middle, into word windows.
- Neighbouring chunks of one section share up to `--overlap` words, rounded down
  to whole sentences. The overlap shrinks when that lets the next paragraph fit
  whole.
- Each chunk stores its heading path, such as `Deployment guide > Rollback`.
  Heading words missing from the chunk's own text are indexed with it, so the
  second half of a long section can still be found by the section's title.
- The text of a chunk is an exact copy of the cited lines, apart from words
  before its start on the first line and after its end on the last line.

### Scoring

BM25 scoring uses `k1 = 1.5`, `b = 0.75` and
`idf = ln(1 + (N - df + 0.5) / (df + 0.5))`, so idf is never negative.

The `LLMClient` protocol is a single method:

```python
class LLMClient(Protocol):
    name: str
    def answer(self, question: str, contexts: Sequence[RetrievedChunk]) -> str: ...
```

`ExtractiveClient` does not generate text. It splits the retrieved chunks into
sentences, scores each by how many distinct question terms it contains, and
returns the best three verbatim, each tagged with the number of the source it
came from. Sentences are found with the same rules the chunker uses, so
"Dr. Smith" and "e.g." do not end one, and lines inside a fenced code block of a
Markdown file are never quoted. `AnthropicClient` sends the numbered sources and
the question in one Messages API request and returns the model's reply.

### Terms

Words are case-folded (so "STRASSE" and "straße" match), stopwords are dropped,
and plural endings are folded: `-s`, `-es` after `ch`, `sh`, `ss` and `x`, and
`-ies`. To make both forms meet, some singular endings are trimmed as well, so
an index term is not always a word: "queries" and "query" are both stored as
`queri`, "movies" and "movie" as `movi`, "caches" and "cache" as `cach`.

## Install

Requires Python 3.11 or newer.

```bash
git clone https://github.com/Aryan774-code/docuquery-rag.git
cd docuquery-rag
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
```

For the optional Claude adapter:

```bash
pip install -e ".[anthropic]"
```

## Usage

The repository includes three short sample documents in `examples/docs`. The
output below is copied from real runs on Linux.

The command can also be run as `python -m docuquery`.

Build the index:

```console
$ docuquery index examples/docs
Indexed 3 files into 9 chunks (157 distinct terms).
Index written to .docuquery/index.json
```

Ask a question:

```console
$ docuquery ask "Where are the logs stored?" --top-k 2
Question: Where are the logs stored?

Answer (extractive):
  Application logs are stored for fourteen days in the central log store. [1]
  Audit logs are kept for one year. [1]

Sources:
  [1] faq.txt:1-13  (score 4.583)
      Harbor FAQ (sample data) Who do I contact when a build fails? Post in the build-help channel first. If nobody answers within thirty minutes, page the on-call...
```

The extractive client is not always this tidy. In the next run the first
sentence answers the question, and the other two are there only because they
share words with it:

```console
$ docuquery ask "How long does a rollback take?" --top-k 2
Question: How long does a rollback take?

Answer (extractive):
  A rollback takes about four minutes because each region is drained before the old build is restored. [1]
  To roll back a release, run `harbor release rollback` with the version tag of the last healthy build. [1]
  Production access is granted only after you complete the incident response training, which takes about two hours. [2]

Sources:
  [1] deployment.md:12-17  (score 4.162)
      ## Rollback To roll back a release, run `harbor release rollback` with the version tag of the last healthy build. A rollback takes about four minutes because...
  [2] onboarding.md:12-16  (score 1.435)
      ## Access requests Request production access through the access portal. Production access is granted only after you complete the incident response training,...
```

A question the documents cannot answer:

```console
$ docuquery ask "What is the capital of France?"
Question: What is the capital of France?

Answer (extractive):
  No indexed passage matches the question.
```

### Searching without an answer

`docuquery search` shows the ranked chunks with their scores, line ranges and
headings, and stops there. It is useful for checking what `ask` works from:

```console
$ docuquery search "staging access" --top-k 2
Query: staging access

[1] onboarding.md:12-16  (score 4.137)  Onboarding > Access requests
    ## Access requests Request production access through the access portal. Production access is granted only after you complete the incident response training,...
[2] deployment.md:19-23  (score 2.376)  Deployment guide > Environments
    ## Environments There are three environments: dev, staging and production. Staging mirrors production settings but uses a smaller database. Every change must...
```

With `--json` each result has `rank`, `score`, `citation`, `chunk_id`, `source`,
`start_line`, `end_line`, `heading` and the full `text`.

`--source GLOB` keeps only chunks from matching files and `--min-score` drops
weak matches. Both work for `search` and `ask` and are applied before `--top-k`:

```console
$ docuquery search "staging access" --source "deploy*" --min-score 2
Query: staging access

[1] deployment.md:19-23  (score 2.376)  Deployment guide > Environments
    ## Environments There are three environments: dev, staging and production. Staging mirrors production settings but uses a smaller database. Every change must...
```

The pattern is matched against the file's path inside the document folder, with
`/` between folders. `*` also matches `/`, so `guides/*` covers subfolders, and
letter case matters. `--source` can be given more than once. Scores are BM25
scores: they depend on the documents and the query, so pick a `--min-score` by
looking at `search` output first.

In text output, control characters from documents, file names and the query are
shown as escapes such as `\x1b`, so a document cannot change terminal colours,
move the cursor or set the window title. `--json` output contains the text
unchanged, in JSON's own escaping.

### Updating the index

Run the same `index` command again after the documents change. Files whose
SHA-256 is the same as last time keep their stored chunks; new and changed files
are chunked, and deleted files are dropped. After one line was added to
`deployment.md`:

```console
$ docuquery index examples/docs
Indexed 3 files into 9 chunks (158 distinct terms).
Changes: 0 added, 1 changed, 0 removed, 2 unchanged.
Index written to .docuquery/index.json
```

Stored chunks are only reused if the index was built with the same settings by a
version that uses the same index format. Otherwise everything is chunked again
and the reason is printed:

```console
$ docuquery index examples/docs --chunk-size 80 --overlap 20
Existing index cannot be reused: it was built with --chunk-size 120 --overlap 30. Rebuilding it.
Indexed 3 files into 10 chunks (158 distinct terms).
Index written to .docuquery/index.json
```

`ask` and `search` stop with an error if the index is corrupt or was written in
another format.

`index` does not replace a file that is not a docuquery index. This protects
against a mistyped `--index`:

```console
$ docuquery index examples/docs --index package.json
error: package.json exists and is not a docuquery index; choose another --index path, or pass --force to replace the file
```

A damaged index file (truncated, or not JSON any more) counts as "not an index"
too, so replacing it also needs `--force`.

Files are left out, with a warning on stderr, when they cannot be read or when
they are symbolic links that lead to a file outside the document folder. The
rest of the folder is still indexed.

### Checking whether the index is current

`docuquery status` hashes the documents again and compares them with the hashes
stored in the index. It writes nothing. After editing `deployment.md` and adding
`new.txt`:

```console
$ docuquery status
Index .docuquery/index.json, built 2026-12-28T18:40:40+00:00 from examples/docs

Changed (1):
  deployment.md

Added (1):
  new.txt

The index is out of date. Run 'docuquery index examples/docs' to update it.
```

The exit code is 0 when the index is current, 1 when it is out of date and 2 on
an error, so it can be used in a script. The folder is the one given to `index`,
as it was typed; if that was a relative path, run `status` from the same place
or pass the folder: `docuquery status path/to/docs`. `--json` prints the same
lists as JSON.

### Measuring retrieval

`docuquery eval` takes a JSON Lines file with one question per line and the
files that answer it, and reports how often those files are retrieved:

```json
{"question": "How long does a rollback take?", "sources": ["deployment.md"]}
```

```console
$ docuquery eval examples/eval/qa.jsonl
8 questions, top 4 chunks each

rank  recall  question
   1    1.00  How long does a rollback take?
   1    1.00  When do releases go out?
   1    1.00  Where are the logs stored?
   1    1.00  What is the size limit for uploads?
   1    1.00  How do I rotate an API token?
   1    1.00  How many reviews does a pull request need?
   1    1.00  How do I get production access?
   1    1.00  Which environments exist and who gets access to staging?

recall@4: 1.000
MRR: 1.000
```

- `rank` is the position of the first retrieved chunk that comes from an
  expected file, or `-` if there is none in the top k.
- `recall` is the share of the expected files that appear in the top k.
  `recall@k` is its mean over all questions.
- `MRR` is the mean of `1 / rank`, counting 0 where there is no rank.

The perfect score above says little: the example has eight easy questions over
three short files. The command is meant for your own questions and documents,
to compare settings such as `--chunk-size` or a change to the tokenizer. It
measures retrieval only; no answer is generated and no model is called. Sources
are compared as exact paths.

### Options

| Command | Option | Default | Meaning |
| --- | --- | --- | --- |
| `index` | `--index PATH` | `.docuquery/index.json` | Where to write the index. |
| `index` | `--chunk-size N` | `120` | Maximum words per chunk. |
| `index` | `--overlap N` | `30` | Maximum words shared by neighbouring chunks. |
| `index` | `--rebuild` | off | Chunk every file again instead of reusing unchanged ones. |
| `index` | `--force` | off | Replace the file at `--index` even if it is not a docuquery index. |
| `status`, `search`, `ask`, `eval` | `--index PATH` | `.docuquery/index.json` | Index file to read. |
| `search`, `ask`, `eval` | `--top-k N` | `4` | Number of chunks to retrieve. |
| `search`, `ask` | `--source GLOB` | all files | Only use chunks from matching files. Repeatable. |
| `search`, `ask` | `--min-score SCORE` | none | Leave out chunks with a lower BM25 score. |
| `ask` | `--llm NAME` | `extractive` | `extractive` or `anthropic`. |
| `ask` | `--max-tokens N` | `4096` | Longest reply to accept from `--llm anthropic`. |
| `ask` | `--timeout SECONDS` | `120` | How long to wait for `--llm anthropic`. Also `DOCUQUERY_TIMEOUT`. |
| `status`, `search`, `ask`, `eval` | `--json` | off | Print the result as JSON. |

### Using Claude for the answer

```bash
pip install -e ".[anthropic]"
# set ANTHROPIC_API_KEY in your environment first
docuquery ask "How long does a rollback take?" --llm anthropic
```

- The key is read from `ANTHROPIC_API_KEY`. If it is missing the command stops
  with an error instead of trying another credential.
- The model is read from `DOCUQUERY_MODEL` and defaults to `claude-sonnet-5-6`.
- Each question is one Messages API request. The token usage reported by the
  API is printed to stderr after the answer.
- Retrieval still happens locally. Only the question and the retrieved chunks,
  with their file names, line ranges and headings, are sent.
- Each chunk is sent inside its own tag, and the tag names carry a random marker
  that is new for every request. The instructions tell the model that text
  inside those tags is data and that only tags with the marker are real, so a
  document cannot close its tag early or pass off its own text as another source
  or as the question. This makes such tricks harder; it does not make the
  model's answer trustworthy when the documents themselves are hostile.
- The request waits at most 120 seconds. Change that with `--timeout` or
  `DOCUQUERY_TIMEOUT`.
- If the reply reaches `--max-tokens` before it is finished, the partial answer
  is still printed, a warning goes to stderr, and `--json` output has
  `"truncated": true` and `"stop_reason": "max_tokens"`.

This path costs money and needs network access. The test suite exercises the
adapter only against a stub client object, so I have not included sample output
for it here.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The suite runs offline in a few seconds. It covers the tokenizer, chunk
boundaries, BM25 scores checked against hand-computed values, index save, load
and incremental updates, both clients, and the CLI. Many of the cases are
generated documents (with and without CRLF line endings and a byte order mark)
whose cited line ranges are compared with the original lines. The Claude
adapter is only ever run against a stub; no test uses the network.

The same checks that run in CI:

```bash
ruff check .
mypy src
pytest --cov=docuquery --cov-fail-under=96
python -m build && twine check dist/*
```

## Limitations

- Retrieval is lexical. A question has to share words with the passage that
  answers it. Synonyms and paraphrases are not matched.
- The stemmer only folds common English plurals, and the stopword list is
  English only. Plurals such as "statuses" and irregular ones such as "indices"
  are not folded.
- Sentences are found by punctuation, with a short list of English
  abbreviations. An unusual abbreviation can be taken for the end of a sentence.
- Only the Markdown that affects chunking is recognised, not the full syntax.
  Long code blocks and tables are split between lines, so a later chunk can miss
  the opening fence or the table header.
- Words are separated by spaces. Text in languages written without spaces, such
  as Chinese or Japanese, is neither chunked nor searched usefully.
- The extractive client quotes sentences; it does not reason, combine facts or
  judge whether a sentence really answers the question.
- The whole index is one JSON file that is loaded into memory for every
  question. This is fine for a few thousand chunks and not designed for more.
- The index does not update itself. `ask` and `search` do not check whether the
  documents have changed, so citations refer to the files as last indexed. Run
  `docuquery status` to see what changed.
- A chunk that starts or ends in the middle of a fenced code block does not show
  where the block began. The extractive client then guesses from the fence
  lines it can see, and can get it wrong.
- An incremental update still reads and hashes every file and rewrites the whole
  index file. It saves the chunking and tokenizing, not the reading and writing.
- Only `.txt` and `.md` files are read. Files are assumed to be UTF-8; for any
  other encoding `index` prints a warning and replaces the invalid bytes.

## Roadmap

- An optional embedding retriever and a hybrid ranking mode.
- A larger evaluation set. `docuquery eval` exists now, but the bundled example
  is too easy to tell two tokenizers apart.

## License

MIT. See [LICENSE](LICENSE).
