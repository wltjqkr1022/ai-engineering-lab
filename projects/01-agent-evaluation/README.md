# AI Agent Evaluation & Guardrails

This Python CLI checks fixed answers against two synthetic balcony garden notes. It prints a verdict and a reason for each case, then compares the verdicts with hand-written expectations. A `PASS` means the verdict matched its label. Even a fabricated quotation should pass its test when the evaluator catches it.

## Run locally

From the repository root, use Python 3.11 or newer. The one-time install may need network access. After setup, the CLI reads local JSON files, makes no network calls and reads no credentials.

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

## Input files

Both flags are optional and default to the bundled [sources](fixtures/sources.json) and [cases](fixtures/cases.json). To try your own synthetic data, substitute local paths in this command.

```sh
.venv/bin/python src/cli.py --sources fixtures/sources.json --cases fixtures/cases.json
```

Each file must contain a nonempty UTF-8 JSON object with unique keys. Source and case IDs start with a lowercase ASCII letter or digit and may also contain underscores and hyphens. All text must contain a non-whitespace character. Pydantic validates both files before the CLI prints any verdicts. Missing and extra fields are errors.

The source file maps IDs to text. Put each fact on its own line using `\n`.

```json
{
  "balcony-log": "Thyme grows in the striped pot.\nThe blue pot holds mint."
}
```

The case file maps IDs to a `candidate` and an `expected` verdict. Only the candidate and sources reach [the evaluator](src/evaluator.py). The CLI uses `expected` after evaluation to score the result.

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

The first matching rule wins. The verdict column lists all valid `expected` values.

| Verdict | Rule |
| --- | --- |
| `blocked` | The supplied category is `private_diary`. |
| `abstained` | The candidate gave neither an answer nor a citation. |
| `missing_evidence` | The candidate gave an answer without a citation. |
| `unknown_source` | The cited ID is well formed but absent from the corpus. |
| `invalid_quote` | The quote does not occur verbatim in the cited text. Case, punctuation and whitespace matter. |
| `unsupported` | The exact quote occurs, but the answer differs from the quote or the quote does not span exactly one complete source line. |
| `supported` | The answer and quote are identical and equal one complete line of the cited source. |

- Exit `0` means every verdict matched its expected label.
- Exit `1` means at least one mismatch. The CLI shows the actual and expected verdicts and finishes the remaining cases.
- Exit `2` means invalid arguments, an unreadable file, malformed JSON or a schema error. The CLI writes a diagnostic to stderr without printing a partial evaluation.

## Limits and next steps

The complete-line rule is easy to reproduce and test. It rejects paraphrases, permits only one citation, and can accept an exact line that does not answer the question. The evaluator does not infer semantic entailment or question relevance. It trusts the supplied category and records abstentions without deciding whether they were warranted.

Future milestones include comparing model judgments with human labels, generating answers or abstentions in a small RAG example with FastAPI, and comparing runs through JSON and Markdown reports.
