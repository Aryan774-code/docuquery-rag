# docuquery-rag

A small command line tool that answers questions from a folder of `.txt` and
`.md` files. It splits the files into chunks along headings, paragraphs and
sentences, ranks the chunks with a BM25 retriever written from scratch, and
prints an answer together with the source passages it came from.

It runs fully offline by default and has no runtime dependencies outside the
Python standard library. An optional adapter can send the retrieved passages to
Claude through the official `anthropic` SDK.

## Why

Most retrieval-augmented generation examples start with an embedding model, a
vector database and an API key. I wanted to understand the retrieval half on
its own terms first: what a chunk is, how BM25 actually scores one, and how far
plain lexical retrieval gets before a language model is involved. This project
is the result. It is small enough to read in one sitting.

## Install

Requires Python 3.11 or newer.

### Install a release

Download the wheel (`docuquery_rag-<version>-py3-none-any.whl`) from the
[Releases page](https://github.com/Aryan774-code/docuquery-rag/releases) and
install the file:

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install docuquery_rag-0.10.0-py3-none-any.whl
```

Do not run `pip install docuquery-rag`. The project is not published on PyPI,
so that name would install nothing or somebody else's package.

A release contains the program only. The sample documents used below are in
the repository, so clone it if you want to follow along.

### Install from a clone

```bash
git clone https://github.com/Aryan774-code/docuquery-rag.git
cd docuquery-rag
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e .
```

For the optional Claude adapter, add the extra: `pip install -e ".[anthropic]"`.

## Quick start

The repository includes three short sample documents in `examples/docs`. The
output below is copied from real runs, and a test runs these commands again and
compares. The command can also be run as `python -m docuquery`.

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

The extractive answerer quotes sentences; it does not write. It is not always
this tidy. In the next run the first sentence answers the question, and the
other two are there only because they share words with it:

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

`docuquery search` shows the ranked chunks without answering, which is useful
for checking what `ask` works from. `--source` keeps only matching files and
`--min-score` drops weak matches:

```console
$ docuquery search "staging access" --source "deploy*" --min-score 2
Query: staging access

[1] deployment.md:19-23  (score 2.376)  Deployment guide > Environments
    ## Environments There are three environments: dev, staging and production. Staging mirrors production settings but uses a smaller database. Every change must...
```

There are three more commands: `index` again after the documents change (only
changed files are chunked again), `status` to see whether the index is out of
date, and `eval` to measure retrieval. The
[tutorial](docs/tutorial.md) walks through all of them in five minutes.

### Using Claude for the answer

```bash
pip install -e ".[anthropic]"
# set ANTHROPIC_API_KEY in your environment first
docuquery ask "How long does a rollback take?" --llm anthropic
```

Retrieval still happens locally. Only the question and the retrieved chunks,
with their file names, line ranges and headings, are sent, in one Messages API
request. This path costs money and needs network access. `--base-url` or
`ANTHROPIC_BASE_URL` sends the request to another server that speaks the
Messages format, such as a local gateway; the key goes to that address only.
The tests run this path only against a stub object and a stub server on
`127.0.0.1`, never a live service, so there is no sample output for it here.
See the [reference](docs/reference.md#using-claude-for-the-answer) and
[SECURITY.md](SECURITY.md).

### Hybrid search (optional, off by default)

`index --embedder` stores a vector per chunk beside the index, made by any
OpenAI-compatible `/v1/embeddings` server (Ollama, for example) or, with the
`embeddings` extra, a local `sentence-transformers` model. `--hybrid` on
`search`, `ask` and `eval` combines the BM25 and vector rankings
([rules](docs/reference.md#hybrid-search)). Without these options nothing
changes and no server is contacted. **How much this helps is not measured
here**: that needs a real model, and the test suite may not download one. It
uses a fake embedder that hashes words, whose scores say nothing about
quality. Measure your own embedder with one line:

```bash
docuquery index examples/handbook --index hb.json --embedder http:MODEL --embeddings-url URL && docuquery eval examples/eval/handbook.jsonl --index hb.json --hybrid --embeddings-url URL
```

**From another program:** with `--json` every command prints one JSON object
with a `schema_version` on stdout and nothing else.
[docs/integration.md](docs/integration.md) has the shapes, the exit codes and
three Python functions that return the same objects.

## How well does it retrieve?

`docuquery eval` scores retrieval against questions with known source files.
The repository has a test set for it: 20 documents in `examples/handbook` and
73 questions in `examples/eval/handbook.jsonl`. With the default settings
(top 4 chunks):

| Kind of question | Questions | recall@1 | recall@3 | recall@4 | MRR |
| --- | --- | --- | --- | --- | --- |
| direct | 20 | 1.000 | 1.000 | 1.000 | 1.000 |
| paraphrase | 20 | 0.600 | 0.750 | 0.800 | 0.688 |
| shared | 16 | 0.875 | 1.000 | 1.000 | 0.938 |
| multi | 6 | 0.306 | 0.694 | 0.833 | 0.833 |
| none | 11 | | | | |
| **all with an answer** | **62** | **0.772** | **0.890** | **0.919** | **0.867** |

- `direct` questions use the document's own words, `paraphrase` questions use
  other words, the words of `shared` questions occur in several files, `multi`
  questions are answered by two or three files, and `none` questions have no
  answer in the handbook.
- For 3 of the 11 `none` questions nothing was retrieved. For the other 8
  something was, because BM25 returns any chunk that shares a word with the
  question. `--min-score` does not fix this cheaply: a threshold high enough
  to empty all 11 also loses about a third of the correct first results.
- **The data is synthetic and was written alongside the tool, by the same
  author.** It shows where lexical retrieval works and where it does not; it is
  not an independent benchmark. No change was made to the tool to improve these
  numbers. They are for the default BM25 search and are the same in 0.10.0 as
  in 0.3.0; a test fails if one of them moves.

[docs/evaluation.md](docs/evaluation.md) has the full run, the questions that
fail and why, and how to score your own documents.

## How it works

```
 folder of .txt/.md/.html/.rst/.jsonl
        |
  structure.py    headings, paragraphs and sentences
  chunking.py     chunks with overlap, line numbers kept for citations
  text.py         case folding, stopword removal, plural folding
  bm25.py         inverted index + Okapi BM25 scoring
  index.py        chunks + postings + file hashes saved as one JSON file
        |
        |  <-- question
  qa.py           top-k chunks
  llm.py          ExtractiveClient (default, offline) or AnthropicClient (optional)
  cli.py          answer + cited sources
  embeddings.py   optional: vectors beside the index and rank fusion (--hybrid)
  api.py          the JSON shapes, and functions that return them
```

- In `.md` files a chunk never crosses a heading; chunks end between paragraphs
  or sentences and keep their line range, heading path and code lines.
- BM25 uses `k1 = 1.5`, `b = 0.75` and an idf that is never negative. Words are
  case-folded, stopwords and contraction endings dropped, plural endings folded.
- The extractive client quotes the three sentences that share the most terms
  with the question, each tagged with its source number.

The [reference](docs/reference.md#how-documents-become-chunks-and-terms) has
the exact rules.

## Documentation

- [Tutorial](docs/tutorial.md): all five commands in five minutes.
- [Reference](docs/reference.md): every command, option, setting and exit code,
  and the chunking and scoring rules.
- [Integration](docs/integration.md): JSON output and exit codes for programs.
- [Evaluation](docs/evaluation.md): the test set, its results and its limits.
- [Troubleshooting](docs/troubleshooting.md): the errors you are most likely to
  see and what to do.
- [SECURITY.md](SECURITY.md): how to report a problem, and what the tool does
  and does not protect against.
- [CONTRIBUTING.md](CONTRIBUTING.md): set-up, the checks to run, and the rule
  that every fix needs a test.
- [CHANGELOG.md](CHANGELOG.md): what changed in each version.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The suite runs offline in a few seconds. It covers the tokenizer, chunk
boundaries, BM25 scores checked against hand-computed values, the index, both
clients, hybrid search, the JSON contract and the CLI, with property-based
tests (`hypothesis`) for chunks, line numbers and scores. The examples in this
README and in `docs/` are run and compared with the text shown. The Claude
adapter and the embedding back ends are only ever run against stubs on
`127.0.0.1` and a fake embedder; no test reaches another machine or loads a
model.

The checks that run in CI are listed in [CONTRIBUTING.md](CONTRIBUTING.md).

## Limitations

- Retrieval is lexical unless you set up hybrid search. A question has to
  share words with the passage that answers it. Synonyms and paraphrases are
  not matched: "bike" does not find "bicycle", and 4 of the 20 paraphrased test
  questions find nothing useful. Hybrid search is there for this, but its
  effect has not been measured with a real model.
- A question the documents cannot answer still retrieves chunks if it shares
  any word with them, and the extractive client then quotes them.
- The stemmer only folds English plurals, and the stopword list is English
  only. Verb forms ("hired", "hiring") are not folded.
- Sentences are found by punctuation, with a short list of English
  abbreviations. An unusual abbreviation can be taken for the end of a sentence.
- Only the Markdown that affects chunking is recognised, not the full syntax.
  Long code blocks and tables are split between lines. A table row that is longer
  than a chunk, or has no `|` at its start and end, can be cut inside the row.
- Words are separated by spaces. Text in languages written without spaces, such
  as Chinese or Japanese, is neither chunked nor searched usefully.
- The extractive client quotes sentences; it does not reason, combine facts or
  judge whether a sentence really answers the question.
- The whole index is one JSON file that is loaded into memory for every
  question. This is fine for a few thousand chunks and not designed for more.
- The index does not update itself. `ask` and `search` do not check whether the
  documents have changed. Run `docuquery status` to see what changed.
- Only `.txt`, `.md`, [HTML, `.rst` and `.jsonl`](docs/features/formats.md) files are
  read, as UTF-8 or, in HTML, the declared character set; `index` warns about others.

## Stability

docuquery stays at 0.x. The JSON shapes and exit codes in
[docs/integration.md](docs/integration.md) will not change inside 0.10.x.
Everything else may: text output, messages, the index and vectors files, and
the Python modules below the three documented functions.

## License

MIT. See [LICENSE](LICENSE).
