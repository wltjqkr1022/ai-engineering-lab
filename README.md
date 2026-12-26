# AI Engineering Lab

[한국어](README.ko.md)

A personal engineering lab for implementing and verifying reliable AI and automation patterns through practical, reproducible projects.

I use hands-on projects to learn and experiment with Python, TypeScript, large language models (LLMs), retrieval-augmented generation (RAG), and AI agents. For each project, I document how data flows through the system, why I chose the design, and what I verified through testing.

## Projects and notes

| Project | Learning goal |
| --- | --- |
| [AI Agent Evaluation & Guardrails](projects/01-agent-evaluation/) | Verify citations and evidence, handle unsupported answers, and compare evaluation results across runs. |
| [Webhook Workflow & Safe Retry Queue](projects/02-webhook-retry-queue/) | Validate webhook requests, process jobs durably, prevent duplicate effects, and recover from failures. |
| [Document Extraction & Idempotent Processing](projects/03-document-extraction/) | Extract and validate structured data from documents and store it safely across repeated runs. |
| [Engineering Notes & Experiments](notes/) | Record architecture, API experiments, test results, implementation decisions, and troubleshooting. |

The first agent evaluation milestone is complete. Webhook processing and document extraction are planned, in that order. Engineering notes are maintained throughout.

## First milestone

Project 01 includes a Python evaluation CLI that runs offline without an external API key. It checks fixed answers and citations against two synthetic balcony garden notes, explains each verdict, and compares it with a hand-written expectation. If an input file is malformed, the CLI reports the error before printing any verdicts.

In one test, the source says to water the blue pot on Fridays, but the quoted text says Mondays. The test passes when the CLI returns `invalid_quote`. This exact-match rule makes the check reproducible, but it also rejects accurate paraphrases.

## Planned verification

- **Agent evaluation** — Compare LLM judgments with human labels and track which verdicts change across runs.
- **Webhook processing** — Send invalid requests, deliver the same event twice, and interrupt a worker. Verify that invalid requests create no jobs, duplicate deliveries produce a single effect, and retries stop at the configured limit.
- **Document extraction** — Test malformed PDFs, missing fields, and inconsistent totals. Verify that the pipeline rejects invalid records and that processing the same valid document again leaves exactly one record in storage.

## Working principles

- Write original code. Use original synthetic data in examples and test fixtures to reproduce representative scenarios and failure modes.
- Keep workplace code, customer information, internal data, and credentials out of the repository.
- Run and test AI-assisted changes before documenting them as implemented.
- Explain why each technology is used and record the limitations observed in experiments.
- Use local environment files for API credentials and share only placeholder values in `.env.example`.
