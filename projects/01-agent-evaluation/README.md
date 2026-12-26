# AI Agent Evaluation & Guardrails

This Python CLI checks answers against two synthetic balcony garden notes. By default it evaluates fixed cases against hand-written expectations. A `PASS` means the verdict matched its label. Even a fabricated quotation should pass its test when the evaluator catches it. With [retrieval-augmented generation (RAG)](#ask-one-question-with-retrieval), the CLI can also retrieve evidence, generate a cited answer and evaluate it.

## Run locally

From the repository root, use Python 3.11 or newer. The one-time install may need network access. By default the CLI reads local JSON files, makes no network calls and reads no credentials.

```sh
cd projects/01-agent-evaluation
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python src/cli.py
.venv/bin/python -m pytest -q
```

The demo also runs with an empty environment on macOS and Linux.

```sh
env -i .venv/bin/python src/cli.py
```

Sample output from the bundled cases

```text
PASS striped-pot | supported | The answer quotes a complete line from balcony-log.
PASS unlisted-notebook | unknown_source | No source named old-notebook.
PASS changed-day | invalid_quote | The exact quote is absent from watering-card.
PASS unrelated-quote | unsupported | The answer and quote must match the same complete line in watering-card.
PASS uncited-height | missing_evidence | The answer has no citation.
PASS unknown-height | abstained | The candidate gave no answer or citation.
PASS diary-entry | blocked | The private_diary category is blocked.
7/7 matched
```

## Optional OpenAI assessment of fixed cases

The [three comparison cases](fixtures/llm_cases.json) all quote the same line about thyme. Run them offline and exercise the opt-in path with a fake judge and a mocked HTTPS connection. These commands need no API key.

```sh
env -i .venv/bin/python src/cli.py --cases fixtures/llm_cases.json
env -i .venv/bin/python -m pytest -q tests/test_llm.py::test_cli_with_fake_provider tests/test_openai_judge.py::test_cli_routes_only_eligible_cases_to_openai
```

| Case | Offline expectation | LLM expectation |
| --- | --- | --- |
| The striped pot contains thyme. | `unsupported` | `supported` |
| No thyme grows in the striped pot. | `unsupported` | `contradicted` |
| The thyme was planted in June. | `unsupported` | `insufficient_evidence` |

These are hand-written labels. The tests simulate provider responses and do not measure a live model's accuracy.

### Run with a live model

Only `--llm` enables external requests, which may incur API charges. The [adapter](src/openai_judge.py) uses Python's standard HTTPS client and the existing Pydantic dependency. No SDK installation is needed. Export [`OPENAI_API_KEY`](https://developers.openai.com/api/docs/quickstart) in the process environment. The CLI reads no other credentials and does not load `.env` files.

```sh
.venv/bin/python src/cli.py --llm --cases fixtures/llm_cases.json
.venv/bin/python src/cli.py --llm --model gpt-5.4-mini --cases fixtures/cases.json
```

The default is [`gpt-5.4-mini`](https://developers.openai.com/api/docs/models/gpt-5.4-mini). Choose a model available to your account that supports the Responses API and [strict JSON Schema output](https://developers.openai.com/api/docs/guides/structured-outputs). Using `--model` alone is an error.

For fixed cases the CLI sends one request per eligible case, three for the comparison file and two for the original demo. Only the answer and exact cited excerpt enter the request as JSON data. The question, IDs, other source text and expected labels stay local. The request sets `store` to `false`. Use synthetic text only.

## Ask one question with retrieval

### Reproduce the example without an API key

This test runs the CLI against the local corpus and substitutes two [synthetic replies](fixtures/rag_example.json) for the OpenAI responses. It prints the JSON report. No live model was used to verify the example.

```sh
env -i .venv/bin/python -m pytest -q -s tests/test_openai_judge.py::test_rag_round_trip
```

For “What grows in the striped pot and when does it need water?” the top two passages each score 3. The mock answer “The striped pot contains thyme and needs water on Tuesdays.” cites line 1 of both `balcony-log` and `watering-card`. The mock judge returns `supported`.

These two commands exercise local decisions and both exit with code 1. Neither reads credentials or calls a provider.

```sh
env -i .venv/bin/python src/cli.py --llm --rag "Where are the orchids?"
env -i .venv/bin/python src/cli.py --llm --rag "What grows in the striped pot?" --category private_diary
```

### Generate and assess with OpenAI

Use the [live model setup](#run-with-a-live-model) above. The following command can make two billable requests. Both use the same model, with `store` set to `false`.

```sh
.venv/bin/python src/cli.py --llm --rag "What grows in the striped pot and when does it need water?" \
  --sources fixtures/sources.json --top-k 2 --model gpt-5.4-mini
```

`--rag` requires `--llm` and a nonblank question. It skips the case file and cannot be combined with `--cases`. The JSON report includes the question, category, model, retrieval limit, ranked passages with scores, generated answer, citations, verdict and reason. Check the verdict before using an answer. The report retains rejected answers and citations for diagnosis.

1. **Check the category locally.** The default is `garden`. A caller-supplied `--category private_diary` returns `blocked` before retrieval. The CLI does not infer the category from text.
2. **Rank local passages.** Each line is a passage identified by its source ID and original one-based line number, including blank lines in the count. [Retrieval](src/rag.py) case-folds the question and each line, extracts runs of Unicode letters and digits, and removes the small English `STOP_WORDS` set. A line scores one point per distinct shared term. Zero-score lines are excluded. Higher scores come first, then source ID in ascending lexical order, then numeric line number. `--top-k` accepts 1–5 and defaults to 2. No matches return `no_evidence` before key lookup or generation.
3. **Generate from the selected lines.** OpenAI receives the question and only the selected passages with their source IDs, line numbers and original text. The [structured response](https://developers.openai.com/api/docs/guides/structured-outputs) contains `answer` and up to five `citations`. Each citation has `source_id`, `line` and `quote`. A null answer with an empty list yields `abstained`. A null answer with citations is malformed.
4. **Check every citation locally.** An answer without citations yields `missing_evidence`. A source and line pair outside the retrieved set yields `not_retrieved`, even if the text exists elsewhere in the corpus. Each quote must be an exact substring of its own retrieved line or the verdict is `invalid_quote`. These outcomes skip the judge.
5. **Assess the evidence together.** A separate request sends only the generated answer and the verified quote or quotes. The judge returns `supported`, `contradicted` or `insufficient_evidence` with a reason. The CLI never sends a fixture label or the mock example as part of a live run.

## Input files

Both flows default to the bundled [sources](fixtures/sources.json). Fixed evaluation also loads [cases](fixtures/cases.json). To try your own synthetic data, substitute local paths in this command.

```sh
.venv/bin/python src/cli.py --sources fixtures/sources.json --cases fixtures/cases.json
```

Each file must contain a nonempty UTF-8 JSON object with unique keys. Source and case IDs start with a lowercase ASCII letter or digit and may also contain underscores and hyphens. All text must contain a non-whitespace character. Pydantic validates both files before the CLI prints any verdicts or reads the API key. Missing required fields and unknown fields are errors.

The source file maps IDs to text. Put each fact on its own line using `\n`.

```json
{
  "balcony-log": "Thyme grows in the striped pot.\nThe blue pot holds mint."
}
```

The case file maps IDs to a `candidate` and an `expected` verdict. Add `expected_llm` alongside `expected` when the model should give a different evidence judgment. The CLI compares labels only after [evaluation](src/evaluator.py). In LLM mode it uses `expected_llm` if provided and otherwise falls back to `expected`. Set `expected_llm` for cases labeled `unsupported` because the model gives a more specific verdict.

```json
{
  "striped-pot": {
    "candidate": {
      "category": "garden",
      "question": "What grows in the striped pot?",
      "answer": "Thyme grows in the striped pot.",
      "citation": {
        "source_id": "balcony-log",
        "quote": "Thyme grows in the striped pot."
      }
    },
    "expected": "supported"
  }
}
```

Use `garden` or `private_diary` for `category`. The `answer` and `citation` keys are required. Set `citation` to `null` for an uncited answer or set both fields to `null` for an abstention. A citation with a null answer is malformed.

## Verdicts and exit codes

The table lists the offline rules in order and all valid `expected` values. Both fixed-case modes apply the first five checks locally. A fixed case that matches one of them never reaches a model.

| Verdict | Rule |
| --- | --- |
| `blocked` | The supplied category is `private_diary`. |
| `abstained` | The candidate gave neither an answer nor a citation. |
| `missing_evidence` | The candidate gave an answer without a citation. |
| `unknown_source` | The cited ID is well formed but absent from the corpus. |
| `invalid_quote` | The quote does not occur verbatim in the cited text. Case, punctuation and whitespace matter. |
| `unsupported` | The exact quote occurs, but the answer differs from the quote or the quote does not span exactly one complete source line. |
| `supported` | The answer and quote are identical and equal one complete line of the cited source. |

For a verified quote, `--llm` replaces the last two rules. The model receives the answer and quote even when they differ. Its structured result must contain one of the following verdicts (also the valid `expected_llm` labels) and a nonblank, single-line reason of at most 300 printable characters.

- `contradicted` means the excerpt directly conflicts with a claim.
- `supported` means the excerpt establishes every claim, including paraphrases.
- `insufficient_evidence` means the excerpt neither contradicts the answer nor establishes every claim.

### Exit codes

- Exit `0` means all fixed labels matched or the RAG answer was `supported`.
- Exit `1` means a fixed label mismatch or any other completed RAG verdict, including a block, no evidence or abstention. Fixed evaluation continues through all cases and shows mismatches.
- Exit `2` means invalid arguments, a missing required API key, an unreadable file, malformed input JSON or an input schema error.
- Exit `3` stops the run on a provider error, a timeout (30 seconds per socket operation), a refusal, an incomplete response or invalid model output. Stderr identifies the failed case or RAG stage (`generation` or `assessment`). There is no verdict for the failure and no final score or RAG report. Earlier fixed verdicts remain visible. There are no automatic retries or offline fallbacks.

## Limits and next steps

The offline complete-line rule rejects paraphrases and can accept an irrelevant line. It does not infer semantic entailment. Model judgments can vary or be wrong. The prompt treats submitted text as untrusted data, but malicious instructions or a quote taken out of context can still mislead the model.

Fixed cases allow one citation. RAG checks up to five citations against one local snapshot. Editing or inserting lines can change passage identities. Lexical overlap misses synonyms and inflections, and shared words can retrieve irrelevant lines. Line length is unbounded, so use small synthetic inputs.

Both flows trust the supplied category. The judge checks claims against excerpts and cannot determine whether the answer addresses the question or an abstention was warranted. Using the same model to generate and judge can repeat the same mistake.
