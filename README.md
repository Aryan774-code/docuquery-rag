# docuquery-rag

A small command line tool that answers questions from a folder of `.txt` and
`.md` files. It splits the files into overlapping chunks, ranks the chunks with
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
  chunking.py     word windows with overlap, line numbers kept for citations
        |
        v
  text.py         lowercase, stopword removal, plural folding
        |
        v
  bm25.py         inverted index + Okapi BM25 scoring
        |
        v
  index.py        chunks + postings saved as one JSON file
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
| `chunking.py` | Finds supported files and cuts each into windows of N words that share M words with the previous window. Records the 1-based line range of every chunk. |
| `text.py` | Tokenizer, stopword list, a plural-only suffix stripper and a sentence splitter. |
| `bm25.py` | `BM25Index`: postings lists, document lengths, idf and scoring. No third-party code. |
| `index.py` | `DocIndex`: builds the index, searches it, and saves or loads it as JSON. |
| `llm.py` | The `LLMClient` protocol and its two implementations. |
| `qa.py` | Retrieve, then answer. Skips the client entirely when nothing is retrieved. |
| `cli.py` | The `docuquery` command. |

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
output below is copied from a real run on Windows with Python 3.14.

Build the index:

```console
$ docuquery index examples/docs
Indexed 3 files into 5 chunks (157 distinct terms).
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
  [1] faq.txt:1-13  (score 4.318)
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
  [1] deployment.md:1-21  (score 2.854)
      # Deployment guide This guide describes how the fictional Harbor service is released. It exists only as sample data for docuquery. ## Release schedule Releas...
  [2] onboarding.md:1-21  (score 0.751)
      # Onboarding Sample handbook page for the fictional Harbor team. Used as demo input for docuquery. ## First week New engineers get a laptop on their first da...
```

A question the documents cannot answer:

```console
$ docuquery ask "What is the capital of France?"
Question: What is the capital of France?

Answer (extractive):
  No indexed passage matches the question.
```

### Options

| Command | Option | Default | Meaning |
| --- | --- | --- | --- |
| `index` | `--index PATH` | `.docuquery/index.json` | Where to write the index. |
| `index` | `--chunk-size N` | `120` | Words per chunk. |
| `index` | `--overlap N` | `30` | Words shared by neighbouring chunks. |
| `ask` | `--index PATH` | `.docuquery/index.json` | Index file to read. |
| `ask` | `--top-k N` | `4` | Number of chunks to retrieve. |
| `ask` | `--llm NAME` | `extractive` | `extractive` or `anthropic`. |
| `ask` | `--json` | off | Print the answer and sources as JSON. |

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
- Retrieval still happens locally. Only the retrieved chunks and the question
  are sent.

This path costs money and needs network access. The test suite exercises the
adapter only against a stub client object, so I have not included sample output
for it here.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The suite has 77 tests and runs offline in under a second. It covers the
tokenizer, chunk boundaries and line numbers, BM25 scores checked against
hand-computed values, index save and load, both clients, and the CLI.

## Limitations

- Retrieval is lexical. A question has to share words with the passage that
  answers it. Synonyms and paraphrases are not matched.
- The stemmer only folds common English plurals, and the stopword list is
  English only.
- Chunks are fixed word windows. They ignore headings and paragraphs, so a
  chunk can start or end in the middle of a sentence, and the extractive client
  can return such a fragment.
- The extractive client quotes sentences; it does not reason, combine facts or
  judge whether a sentence really answers the question.
- The whole index is one JSON file that is loaded into memory for every
  question. This is fine for a few thousand chunks and not designed for more.
- Any change to the documents needs a full re-index.
- Only `.txt` and `.md` files are read. Files are assumed to be UTF-8.

## Roadmap

- Chunking that respects Markdown headings and paragraph boundaries.
- Incremental indexing based on file modification times.
- An optional embedding retriever and a hybrid ranking mode.
- A `docuquery search` command that shows retrieval results without answering.
- A small evaluation set to measure retrieval quality when changing the tokenizer.

## License

MIT. See [LICENSE](LICENSE).
