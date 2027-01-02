# Using docuquery from another program

This page is the contract for programs that run docuquery or import it. The
JSON shapes and exit codes described here do not change inside one 0.x series. A new
key may be added in a later 0.x release; a key is not removed or given another
meaning without `schema_version` going up. Everything outside this page (the
text output, the wording of messages, the index file) may change.

The examples are real output. A test runs every command on this page and
compares the result with what is shown, and checks the shapes again with other
documents.

## Rules for every command

- Pass `--json`. Standard output then carries exactly one JSON object and
  nothing else. Progress lines, warnings (`warning: ...`), errors
  (`error: ...`) and the token usage line of `--llm anthropic` go to standard
  error.
- When a command fails, standard output is empty. Read the exit code first.
- Every object has `schema_version`, currently `1`.
- The output is UTF-8 when standard output is UTF-8. With any other encoding,
  which is what a pipe on Windows gets unless `PYTHONUTF8=1` is set, every
  non-ASCII character is written as a JSON escape (`\u00e9`), so the bytes
  decode the same way whatever the reader assumes.
- Start the program with an argument list, not a shell string, so a question
  with quotes or `&` in it needs no escaping:
  `subprocess.run(["docuquery", "search", question, "--index", path, "--json"])`.
  A query that starts with `-` has to follow `--`:
  `["docuquery", "search", "--index", path, "--json", "--", "-v flag"]`.
- Paths in the output use `/` on every platform.
- Nothing is read from standard input, and no command asks a question.

## Exit codes

| Code | Meaning | When |
| --- | --- | --- |
| 0 | Success | The command did what it was asked. `search`, `ask` and `eval` also exit with 0 when nothing was found: look at `results`, `sources` or the scores. |
| 1 | Ran, but the outcome is negative | `status`: the index is out of date (the JSON is still printed). `index`: no content was found in any supported file, or the embedder failed; nothing was written. `ask`, `search`, `eval`: the answerer or the embeddings server failed (no API key, SDK not installed, request error, refusal, empty reply). |
| 2 | Bad usage or bad input | An unknown option or a missing argument (reported by the argument parser), an option value that cannot be used, an index, folder, question file or vectors file that is missing or cannot be read, `--hybrid` with vectors that do not fit. Nothing was written. |
| 3 | Partial result | `index` only: the index was written, but at least one file was left out because it could not be read, is in a folder that could not be listed, or is a link that leads out of the folder, or a line of a `.jsonl` file was left out because it is not a JSON object. The JSON has `"partial": true` and lists the files in `skipped`. |

Code 2 covers both a wrong command line and wrong input, because the argument
parser uses 2 for the first and docuquery has always used 2 for the second.
The message on standard error tells them apart.

## The commands

### `docuquery index <directory> --json`

```console
$ docuquery index examples/docs --index index.json --json
{
  "schema_version": 1,
  "index": "index.json",
  "root": "examples/docs",
  "files": 3,
  "chunks": 9,
  "terms": 157,
  "reused": false,
  "added": [
    "deployment.md",
    "faq.txt",
    "onboarding.md"
  ],
  "changed": [],
  "removed": [],
  "unchanged": 0,
  "undecodable": [],
  "skipped": [],
  "partial": false,
  "notes": [],
  "vectors": null
}
```

| Key | Type | Meaning |
| --- | --- | --- |
| `schema_version` | integer | `1`. |
| `index` | string | The index file that was written. |
| `root` | string | The document folder, as it was given. |
| `files` | integer | Files that produced at least one chunk. |
| `chunks` | integer | Chunks in the index. |
| `terms` | integer | Distinct index terms. |
| `reused` | boolean | Whether an existing index was updated. When false, every file is listed in `added`. |
| `added`, `changed`, `removed` | lists of strings | File paths, relative to `root`, compared with the previous index. |
| `unchanged` | integer | How many files kept their stored chunks. |
| `undecodable` | list of strings | Files that are not valid UTF-8, nor, for an HTML file, in the character set it declares; they were indexed with the invalid bytes replaced. |
| `skipped` | list of objects | Files that were left out, each with `file` and `reason`. A folder that could not be listed is named once, in place of its files. A `.jsonl` file with lines that are not JSON objects is listed too; its other lines are indexed. |
| `partial` | boolean | True when `skipped` is not empty. The exit code is then 3. |
| `notes` | list of objects | Files that were read but have content without text to index, each with `file` and `note`: a `.jsonl` file with records that have no text in the chosen fields, or an HTML file without visible text. Listed on every run, also when the file is unchanged. Not an error: `partial` and the exit code do not depend on it. New in 0.6.0. |
| `vectors` | object or null | Null unless `--embedder` was given. Otherwise `path` (the vectors file), `embedder` (its name), `dimension` (the vector length), `embedded` (chunks sent to the embedder in this run) and `reused` (chunks whose stored vector was kept). |

### `docuquery status [directory] --json`

```console
$ docuquery status --index index.json --json
{
  "schema_version": 1,
  "index": "index.json",
  "root": "examples/docs",
  "built_at": "2026-12-29T14:48:08+00:00",
  "stale": false,
  "changed": [],
  "added": [],
  "removed": [],
  "unchanged": 3,
  "skipped": []
}
```

| Key | Type | Meaning |
| --- | --- | --- |
| `schema_version` | integer | `1`. |
| `index`, `root` | strings | The index file and the folder it was compared with. |
| `built_at` | string | When the index was built, ISO 8601 in UTC. |
| `stale` | boolean | True when any file was changed, added or removed. The exit code is then 1. |
| `changed`, `added`, `removed` | lists of strings | File paths relative to `root`. |
| `unchanged` | integer | How many files are the same. |
| `skipped` | list of objects | Files that could not be compared, and folders that could not be listed, each with `file` and `reason`. Their files in the index are in `removed`. |

### `docuquery search <query> --json`

```console
$ docuquery search "staging access" --index index.json --top-k 1 --json
{
  "schema_version": 1,
  "query": "staging access",
  "mode": "bm25",
  "results": [
    {
      "rank": 1,
      "score": 4.1369,
      "citation": "onboarding.md:12-16",
      "chunk_id": "onboarding.md#2",
      "source": "onboarding.md",
      "start_line": 12,
      "end_line": 16,
      "heading": "Onboarding > Access requests",
      "text": "## Access requests\n\nRequest production access through the access portal. Production access is\ngranted only after you complete the incident response training, which takes\nabout two hours. Access to the staging environment is granted automatically."
    }
  ]
}
```

| Key | Type | Meaning |
| --- | --- | --- |
| `schema_version` | integer | `1`. |
| `query` | string | The query as given. |
| `mode` | string | `bm25`, or `hybrid` when `--hybrid` was given. |
| `results` | list of passages | Best first. Empty when nothing matches. |

A passage, here and in `ask`:

| Key | Type | Meaning |
| --- | --- | --- |
| `rank` | integer | 1 for the best passage. |
| `score` | number | The BM25 score, rounded to four decimals. In `hybrid` mode the fused score, between 0 and 1. Only comparable within one result list. |
| `citation` | string | `source:start_line-end_line`. |
| `chunk_id` | string | `source#n`, the passage's number within its file. |
| `source` | string | The file, relative to the document folder, with `/` between folders. |
| `start_line`, `end_line` | integers | The line range in the file, counted from 1, both ends included. |
| `heading` | string | The Markdown heading path above the passage, or `""`. |
| `text` | string | The full text of the passage. |

In `hybrid` mode each passage has four more keys: `bm25_rank` and `bm25_score`
(null for a passage that shares no term with the query), and `vector_rank` and
`similarity` (the cosine similarity; both null for a passage that
`--min-similarity` removed).

### `docuquery ask <question> --json`

```console
$ docuquery ask "Where are the logs stored?" --index index.json --top-k 1 --json
{
  "schema_version": 1,
  "question": "Where are the logs stored?",
  "answer": "Application logs are stored for fourteen days in the central log store. [1]\nAudit logs are kept for one year. [1]",
  "client": "extractive",
  "truncated": false,
  "stop_reason": null,
  "usage": null,
  "mode": "bm25",
  "sources": [
    {
      "rank": 1,
      "score": 4.5834,
      "citation": "faq.txt:1-13",
      "chunk_id": "faq.txt#0",
      "source": "faq.txt",
      "start_line": 1,
      "end_line": 13,
      "heading": "",
      "text": "Harbor FAQ (sample data)\n\nWho do I contact when a build fails?\nPost in the build-help channel first. If nobody answers within thirty minutes, page the on-call engineer.\n\nWhere are the logs stored?\nApplication logs are stored for fourteen days in the central log store. Audit logs are kept for one year.\n\nHow do I rotate an API token?\nOpen the settings page, choose Tokens, and select Rotate. The old token keeps working for one hour so running jobs are not interrupted.\n\nWhat is the size limit for uploads?\nUploads are limited to 50 megabytes per file. Larger files must be split before uploading."
    }
  ],
  "cited": [
    {
      "rank": 1,
      "score": 4.5834,
      "citation": "faq.txt:1-13",
      "chunk_id": "faq.txt#0",
      "source": "faq.txt",
      "start_line": 1,
      "end_line": 13,
      "heading": "",
      "text": "Harbor FAQ (sample data)\n\nWho do I contact when a build fails?\nPost in the build-help channel first. If nobody answers within thirty minutes, page the on-call engineer.\n\nWhere are the logs stored?\nApplication logs are stored for fourteen days in the central log store. Audit logs are kept for one year.\n\nHow do I rotate an API token?\nOpen the settings page, choose Tokens, and select Rotate. The old token keeps working for one hour so running jobs are not interrupted.\n\nWhat is the size limit for uploads?\nUploads are limited to 50 megabytes per file. Larger files must be split before uploading."
    }
  ]
}
```

| Key | Type | Meaning |
| --- | --- | --- |
| `schema_version` | integer | `1`. |
| `question` | string | The question as given. |
| `answer` | string | The answer text. `"No indexed passage matches the question."` when nothing was retrieved; the extractive answerer says `"No sentence in the retrieved passages matches the question."` when it finds nothing to quote. |
| `client` | string | `extractive` or `anthropic`. |
| `truncated` | boolean | True when the reply was cut off at `--max-tokens`. |
| `stop_reason` | string or null | The stop reason the Messages API gave; null for the extractive answerer. |
| `usage` | object or null | `input_tokens` and `output_tokens` as reported by the Messages API; null for the extractive answerer and when nothing was retrieved. |
| `mode` | string | `bm25` or `hybrid`. |
| `sources` | list of passages | Every passage that was retrieved and given to the answerer, as in `search`. |
| `cited` | list of passages | The members of `sources` whose number the answer cites in square brackets, such as `[1]` or `[1, 3]`, best first. The extractive answerer cites every sentence it quotes and names the passages itself, so a `[2]` inside a quoted sentence does not count. With `--llm anthropic` this is read from the model's text, so it is as reliable as the model's habit of citing. |

### `docuquery eval <questions> --json`

```console
$ docuquery eval examples/eval/qa.jsonl --index index.json --top-k 1 --json
{
  "schema_version": 1,
  "mode": "bm25",
  "top_k": 1,
  "questions": 8,
  "answerable": 8,
  "recall_at_k": 0.9375,
  "recall_at": {
    "1": 0.9375
  },
  "mrr": 1.0,
  "no_answer": {
    "questions": 0,
    "correct": 0
  },
  "results": [
    {
      "question": "How long does a rollback take?",
      "expected": [
        "deployment.md"
      ],
      "retrieved": [
        "deployment.md"
      ],
      "first_rank": 1,
      "recall": 1.0,
      "reciprocal_rank": 1.0
    },
    {
      "question": "When do releases go out?",
      "expected": [
        "deployment.md"
      ],
      "retrieved": [
        "deployment.md"
      ],
      "first_rank": 1,
      "recall": 1.0,
      "reciprocal_rank": 1.0
    },
    {
      "question": "Where are the logs stored?",
      "expected": [
        "faq.txt"
      ],
      "retrieved": [
        "faq.txt"
      ],
      "first_rank": 1,
      "recall": 1.0,
      "reciprocal_rank": 1.0
    },
    {
      "question": "What is the size limit for uploads?",
      "expected": [
        "faq.txt"
      ],
      "retrieved": [
        "faq.txt"
      ],
      "first_rank": 1,
      "recall": 1.0,
      "reciprocal_rank": 1.0
    },
    {
      "question": "How do I rotate an API token?",
      "expected": [
        "faq.txt"
      ],
      "retrieved": [
        "faq.txt"
      ],
      "first_rank": 1,
      "recall": 1.0,
      "reciprocal_rank": 1.0
    },
    {
      "question": "How many reviews does a pull request need?",
      "expected": [
        "onboarding.md"
      ],
      "retrieved": [
        "onboarding.md"
      ],
      "first_rank": 1,
      "recall": 1.0,
      "reciprocal_rank": 1.0
    },
    {
      "question": "How do I get production access?",
      "expected": [
        "onboarding.md"
      ],
      "retrieved": [
        "onboarding.md"
      ],
      "first_rank": 1,
      "recall": 1.0,
      "reciprocal_rank": 1.0
    },
    {
      "question": "Which environments exist and who gets access to staging?",
      "expected": [
        "deployment.md",
        "onboarding.md"
      ],
      "retrieved": [
        "onboarding.md"
      ],
      "first_rank": 1,
      "recall": 0.5,
      "reciprocal_rank": 1.0
    }
  ]
}
```

| Key | Type | Meaning |
| --- | --- | --- |
| `schema_version` | integer | `1`. |
| `mode` | string | `bm25` or `hybrid`. |
| `top_k` | integer | Passages retrieved per question. |
| `questions`, `answerable` | integers | All questions, and those with at least one expected source. |
| `recall_at_k`, `mrr` | numbers or null | Means over the answerable questions; null when there are none. |
| `recall_at` | object or null | Recall at ranks 1, 3 and `top_k`, keyed by the rank as a string. |
| `no_answer` | object | `questions` without an expected source, and how many of them were `correct` (nothing retrieved). |
| `by_kind` | object | Only present when the question file has kinds: the same counts and means per kind. |
| `results` | list of objects | Per question: `question`, `kind` (only if the file gives one), `expected`, `retrieved` (the source of each passage, best first), `first_rank` (or null), `recall` and `reciprocal_rank`. |

## From Python

The same objects are returned by three functions, for programs that would
rather import than start a process:

```python
from docuquery import answer_question, index_documents, search_documents

index_documents("examples/docs", "index.json")           # index --json
found = search_documents("index.json", "staging access", top_k=1)   # search --json
reply = answer_question("index.json", "Where are the logs stored?") # ask --json
print(found["results"][0]["citation"], reply["answer"])
```

- `index_documents(directory, index_path, *, chunk_size=None, overlap=None,
  rebuild=False, embedder=None, force=False)`. Without `chunk_size` and `overlap`, the values of
  the existing index are kept; a new index gets 120 and 30.
  As with the command, a file at `index_path` that is not an index is only replaced
  with `force=True`, and a document inside `directory` never is; otherwise it raises
  `ValueError`.
- `search_documents(index_path, query, *, top_k=4, sources=(), min_score=None,
  embedder=None, weight=0.5, min_similarity=None)`
- `answer_question(index_path, question, *, client=None, top_k=4, sources=(),
  min_score=None, embedder=None, weight=0.5, min_similarity=None)`

They print nothing and raise instead of returning an exit code:
`FileNotFoundError` and `docuquery.index.IndexFormatError` for the index,
`NotADirectoryError` and `ValueError` from `index_documents`,
`docuquery.embeddings.VectorStoreError` and
`docuquery.embeddings.EmbeddingError` for hybrid search, and
`docuquery.llm.LLMError` from an answerer. `client` is any object with a
`name` and an `answer(question, contexts)` method; the default is the offline
`docuquery.llm.ExtractiveClient`. `embedder` is any object with a `name` and
an `embed(texts)` method; passing one makes the search hybrid.
`index_documents` writes the index even when files were skipped; check
`partial`, and `notes` for files that had no text to index.

## Sending Claude requests through a gateway

`ask --llm anthropic` sends one Messages API request (`POST /v1/messages`)
through the official SDK. The address comes from `--base-url`, then the
`ANTHROPIC_BASE_URL` environment variable, then the SDK's default. Any server
that speaks the Messages format can be named, for example a local gateway:

```bash
docuquery ask "How long does a rollback take?" --llm anthropic --base-url http://127.0.0.1:8080 --json
```

`ANTHROPIC_API_KEY` is sent to that address and to no other: redirects are
not followed. If the gateway has its own key, put that key in
`ANTHROPIC_API_KEY`. The tests run this path with the real SDK against a stub
on `127.0.0.1`; it has never been run against a live service by the test
suite.
