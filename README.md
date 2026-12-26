# AI Engineering Lab

[한국어](README.ko.md)

A personal lab for learning AI and software engineering through implementation, testing, and experiments. Each project records its data flow, the reasoning behind technical choices, and what was verified by running it.

## Planned projects

| Project | Learning goal |
| --- | --- |
| [AI Agent Evaluation & Guardrails](projects/01-agent-evaluation/) | Verify citations and evidence, handle unsupported answers, and compare evaluation results across runs. |
| [Webhook Workflow & Safe Retry Queue](projects/02-webhook-retry-queue/) | Validate webhook requests, process jobs durably, prevent duplicate effects, and recover from failures. |
| [Document Extraction & Idempotent Processing](projects/03-document-extraction/) | Extract and validate structured data from documents and store it safely across repeated runs. |
| [Engineering Notes & Experiments](notes/) | Record architecture, API experiments, test results, implementation decisions, and troubleshooting. |

The implementation order is agent evaluation, webhook processing, then document extraction. Engineering notes are maintained throughout.

## Working principles

- Write original code and use synthetic data in examples and test fixtures.
- Keep workplace code, customer information, internal data, and credentials out of the repository.
- Run and test AI-assisted changes before documenting them as implemented.
- Explain why each technology is used and record the limitations observed in experiments.
- Use local environment files for API credentials and share only placeholder values in `.env.example`.

## First milestone

Build a Python CLI that evaluates fixed answers against a small set of synthetic sources. It should run without an API key and explain each verdict.
