# AI Agent Evaluation & Guardrails

This Python CLI checks fixed answers against two synthetic balcony garden notes. It prints a verdict and a reason for each case, then compares the verdicts with hand-written expectations. A `PASS` means the verdict matched its label. Even a fabricated quotation should pass its test when the evaluator catches it.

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

## Optional OpenAI assessment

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

The CLI sends one request for each eligible case, three for the comparison file and two for the original demo. Only the answer and exact cited excerpt enter the request as JSON data. The question, IDs, other source text and expected labels stay local. The request sets `store` to `false`. Use synthetic text only.

## Input files

The two file flags default to the bundled [sources](fixtures/sources.json) and [cases](fixtures/cases.json). To try your own synthetic data, substitute local paths in this command.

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

The table lists the offline rules in order and all valid `expected` values. Both modes apply the first five checks locally. A case that matches one of them never reaches a model.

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

- Exit `0` means every verdict matched its expected label.
- Exit `1` means at least one mismatch. The CLI shows the actual and expected verdicts and finishes the remaining cases.
- Exit `2` means invalid arguments, a missing API key in LLM mode, an unreadable file, malformed JSON or a schema error. No cases run.
- Exit `3` stops the run on a provider error, a timeout (30 seconds per socket operation), a refusal, an incomplete response or invalid output. The CLI prints the case ID and an error to stderr. Earlier verdicts remain visible. The failed case receives no verdict and the CLI omits the final score. There are no automatic retries or offline fallbacks.

## Limits and next steps

The offline complete-line rule rejects paraphrases and can accept an irrelevant line. It does not infer semantic entailment. Model judgments can vary or be wrong. The prompt treats submitted text as untrusted data, but malicious instructions or a quote taken out of context can still mislead the model.

Both modes allow one citation, trust the supplied category, and skip question relevance and whether an abstention was warranted. Future work includes measuring live model disagreements with the labels and comparing runs.
