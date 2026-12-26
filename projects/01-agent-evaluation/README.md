# AI Agent Evaluation & Guardrails

Evaluate whether an agent's answer cites known sources and whether those sources support its claims. Record the verdict and its reason for each test case.

## Planned milestones

1. Write synthetic sources and evaluation cases covering supported answers, unknown citations, unrelated evidence, insufficient evidence, and blocked requests.
2. Build a Python CLI with Pydantic input validation and deterministic pytest tests.
3. Compare LLM-assisted evidence judgments against human-labeled cases and record disagreements.
4. Add answer, abstention, and blocking behavior, then connect a small RAG example through FastAPI.
5. Generate JSON and Markdown reports for comparing runs.

Use `src/` for implementation, `tests/` for automated tests, and `fixtures/` for synthetic sources and evaluation cases.
