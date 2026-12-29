# Tutorial: five commands in five minutes

This walk-through uses only files that come with the repository. Run the
commands from the top folder of a clone, after `pip install -e .` (see the
[README](../README.md#install)). Every block below is real output, and a test
runs the whole page again on each change to the program.

## 1. Build an index

`examples/docs` holds three short documents about a fictional service called
Harbor. `index` reads them, cuts them into chunks and writes one file:

```console
$ docuquery index examples/docs
Indexed 3 files into 9 chunks (157 distinct terms).
Index written to .docuquery/index.json
```

The index is plain JSON in `.docuquery/index.json`, in the folder you ran the
command from. Use `--index PATH` to put it somewhere else.

## 2. Ask a question

```console
$ docuquery ask "How do I rotate an API token?" --top-k 1
Question: How do I rotate an API token?

Answer (extractive):
  Open the settings page, choose Tokens, and select Rotate. [1]
  The old token keeps working for one hour so running jobs are not interrupted. [1]

Sources:
  [1] faq.txt:1-13  (score 5.421)
      Harbor FAQ (sample data) Who do I contact when a build fails? Post in the build-help channel first. If nobody answers within thirty minutes, page the on-call...
```

The answer is made of sentences quoted from the documents, and each ends with
the number of the source it came from. Under "Sources", `faq.txt:1-13` means
lines 1 to 13 of that file, and the score is the BM25 score of the chunk.

No model wrote that answer. The default answerer picks the sentences that
share the most words with the question. When no chunk shares a word with the
question, it says so:

```console
$ docuquery ask "What is the capital of France?"
Question: What is the capital of France?

Answer (extractive):
  No indexed passage matches the question.
```

## 3. Look at what was retrieved

`search` stops after the retrieval step. It also shows the headings a chunk
sits under:

```console
$ docuquery search "staging access" --top-k 2
Query: staging access

[1] onboarding.md:12-16  (score 4.137)  Onboarding > Access requests
    ## Access requests Request production access through the access portal. Production access is granted only after you complete the incident response training,...
[2] deployment.md:19-23  (score 2.376)  Deployment guide > Environments
    ## Environments There are three environments: dev, staging and production. Staging mirrors production settings but uses a smaller database. Every change must...
```

Narrow a search to some files with `--source`, which takes a pattern, and drop
weak matches with `--min-score`:

```console
$ docuquery search "staging access" --source "deploy*" --min-score 2
Query: staging access

[1] deployment.md:19-23  (score 2.376)  Deployment guide > Environments
    ## Environments There are three environments: dev, staging and production. Staging mirrors production settings but uses a smaller database. Every change must...
```

Add `--json` to `search` or `ask` to get the same result as JSON, with the full
text of every chunk.

## 4. Change a document

Add a line to one of the files:

```console
$ echo "Rollbacks are announced in the releases channel." >> examples/docs/deployment.md
```

Questions are still answered from the old index. `status` tells you that it is
out of date (and exits with code 1, so a script can check):

```console
$ docuquery status
Index .docuquery/index.json, built 2026-12-29T03:37:07+00:00 from examples/docs

Changed (1):
  deployment.md

The index is out of date. Run 'docuquery index examples/docs' to update it.
```

Run `index` again. Only the changed file is chunked again:

```console
$ docuquery index examples/docs
Indexed 3 files into 9 chunks (158 distinct terms).
Changes: 0 added, 1 changed, 0 removed, 2 unchanged.
Index written to .docuquery/index.json
$ docuquery ask "Where are rollbacks announced?" --top-k 1
Question: Where are rollbacks announced?

Answer (extractive):
  Rollbacks are announced in the releases channel. [1]

Sources:
  [1] deployment.md:19-24  (score 3.267)
      ## Environments There are three environments: dev, staging and production. Staging mirrors production settings but uses a smaller database. Every change must...
```

## 5. Measure retrieval

`eval` takes a file of questions with the files that should answer them, and
reports how often those files are retrieved:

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

recall@1: 0.938
recall@3: 1.000
recall@4: 1.000
MRR: 1.000
```

`rank` is the position of the first chunk from an expected file. All eight
questions here are easy. The repository has a harder set of 73 questions over
20 documents; [evaluation.md](evaluation.md) shows how it scores and how to
write such a file for your own documents.

## Where next

- [reference.md](reference.md) lists every option.
- [troubleshooting.md](troubleshooting.md) explains the common errors.
- To have Claude write the answer in place of quoted sentences, see
  ["Using Claude for the answer"](reference.md#using-claude-for-the-answer).
  That needs an API key, network access and money; nothing else here does.
- `git checkout examples/docs/deployment.md` undoes the edit from step 4.
