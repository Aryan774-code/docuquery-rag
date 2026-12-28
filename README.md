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
  text.py         lowercase, stopword removal, plural folding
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
| `text.py` | Tokenizer, stopword list, a plural-only suffix stripper and a sentence splitter. |
| `bm25.py` | `BM25Index`: postings lists, document lengths, idf and scoring. No third-party code. |
| `index.py` | `DocIndex`: builds or updates the index, searches it, and saves or loads it as JSON. |
| `llm.py` | The `LLMClient` protocol and its two implementations. |
| `qa.py` | Retrieve, then answer. Skips the client entirely when nothing is retrieved. |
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
came from. `AnthropicClient` sends the numbered sources and the question in one
Messages API request and returns the model's reply.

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
output below is copied from a real run on Linux with Python 3.14.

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

### Options

| Command | Option | Default | Meaning |
| --- | --- | --- | --- |
| `index` | `--index PATH` | `.docuquery/index.json` | Where to write the index. |
| `index` | `--chunk-size N` | `120` | Maximum words per chunk. |
| `index` | `--overlap N` | `30` | Maximum words shared by neighbouring chunks. |
| `index` | `--rebuild` | off | Chunk every file again instead of reusing unchanged ones. |
| `search`, `ask` | `--index PATH` | `.docuquery/index.json` | Index file to read. |
| `search`, `ask` | `--top-k N` | `4` | Number of chunks to retrieve. |
| `ask` | `--llm NAME` | `extractive` | `extractive` or `anthropic`. |
| `search`, `ask` | `--json` | off | Print the result as JSON. |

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

This path costs money and needs network access. The test suite exercises the
adapter only against a stub client object, so I have not included sample output
for it here.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The suite has 442 test cases and runs offline in about a second. It covers the
tokenizer, chunk boundaries, BM25 scores checked against hand-computed values,
index save, load and incremental updates, both clients, and the CLI. 300 of the
cases are generated documents (with and without CRLF line endings and a byte
order mark) whose cited line ranges are compared with the original lines.

## Limitations

- Retrieval is lexical. A question has to share words with the passage that
  answers it. Synonyms and paraphrases are not matched.
- The stemmer only folds common English plurals, and the stopword list is
  English only.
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
  documents have changed, so citations refer to the files as last indexed.
- An incremental update still reads and hashes every file and rewrites the whole
  index file. It saves the chunking and tokenizing, not the reading and writing.
- Only `.txt` and `.md` files are read. Files are assumed to be UTF-8; for any
  other encoding `index` prints a warning and replaces the invalid bytes.

## Roadmap

- An optional embedding retriever and a hybrid ranking mode.
- A small evaluation set to measure retrieval quality when changing the tokenizer.

## License

MIT. See [LICENSE](LICENSE).
