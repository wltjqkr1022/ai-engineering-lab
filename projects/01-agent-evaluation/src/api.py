"""Local HTTP interface to the same RAG pipeline as the CLI."""

from collections.abc import Callable
from os import getenv

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import Field

from evaluator import ResultVerdict, Text
from inputs import FIXTURES, Sources, load
from openai_judge import DEFAULT_MODEL, OpenAIJudge
from rag import GeneratedAnswer, Passage, RagProvider, RagQuery, run_rag


class EvaluationRequest(RagQuery):
    question: Text = Field(max_length=2000)


class EvaluationResponse(RagQuery, GeneratedAnswer):
    model: Text
    retrieved: list[Passage]
    verdict: ResultVerdict
    reason: Text


def _provider() -> OpenAIJudge:
    key = getenv("OPENAI_API_KEY", "").strip()
    if not key:
        raise HTTPException(status_code=503, detail="Provider is not configured.")
    return OpenAIJudge(DEFAULT_MODEL, key)


def create_app(provider_factory: Callable[[], RagProvider] = _provider) -> FastAPI:
    app = FastAPI(openapi_url=None)
    sources = load(FIXTURES / "sources.json", Sources)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        # Validation errors can include submitted secrets and arbitrary field names.
        return JSONResponse(status_code=422, content={"detail": "Invalid evaluation request."})

    @app.exception_handler(Exception)
    async def internal_error(request: Request, exc: Exception):
        return JSONResponse(status_code=500, content={"detail": "Internal server error."})

    @app.post("/rag/evaluate", response_model=EvaluationResponse)
    def evaluate(payload: EvaluationRequest, request: Request):
        if request.query_params:
            raise HTTPException(status_code=422, detail="Invalid evaluation request.")
        report, failure = run_rag(payload, sources, DEFAULT_MODEL, provider_factory)
        if failure:
            raise HTTPException(status_code=502, detail=f"Provider failed during {failure.stage}.")
        return report

    return app
