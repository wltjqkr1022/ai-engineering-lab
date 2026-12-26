import json
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

import api
import openai_judge
from evaluator import Assessment, AssessmentError
from inputs import FIXTURES
from rag import GeneratedAnswer

EXAMPLE = json.loads((FIXTURES / "rag_example.json").read_text(encoding="utf-8"))
QUESTION = EXAMPLE["question"]
URL = "/rag/evaluate"


@pytest.fixture
def provider():
    judge = Mock(spec=openai_judge.OpenAIJudge)
    judge.generate.return_value = GeneratedAnswer.model_validate(EXAMPLE["generation"])
    judge.assess.return_value = Assessment.model_validate(EXAMPLE["assessment"])
    return judge


def test_question_to_verdict_with_local_retrieval(provider, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    with TestClient(api.create_app(lambda: provider)) as client:
        response = client.post(URL, json={"question": QUESTION})
    assert response.status_code == 200
    result = response.json()
    assert result == {
        "question": QUESTION, "category": "garden", "top_k": 2, "model": "gpt-5.4-mini",
        "retrieved": [
            {"source_id": "balcony-log", "line": 1, "score": 3,
             "text": "Thyme grows in the striped pot."},
            {"source_id": "watering-card", "line": 1, "score": 3,
             "text": "The striped pot needs water on Tuesdays."},
        ],
        **EXAMPLE["generation"],
        **EXAMPLE["assessment"],
    }
    provider.generate.assert_called_once()
    question, passages = provider.generate.call_args.args
    assert question == QUESTION
    assert [p.model_dump() for p in passages] == result["retrieved"]
    quotes = [c["quote"] for c in result["citations"]]
    provider.assess.assert_called_once_with(result["answer"], quotes)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("answer,verdict,reason", [
    ("No thyme grows there.", "contradicted", "The passage says thyme grows there."),
    ("The thyme was planted in June.", "insufficient_evidence", "The date is absent."),
])
def test_negative_judgments_are_completed_results(provider, monkeypatch, answer, verdict, reason):
    citation = EXAMPLE["generation"]["citations"][0]
    provider.generate.return_value = GeneratedAnswer(answer=answer, citations=[citation])
    provider.assess.return_value = Assessment(verdict=verdict, reason=reason)
    factory = Mock(return_value=provider)
    monkeypatch.setattr(api, "getenv", lambda key, default: {"OPENAI_API_KEY": "server-key"}[key])
    monkeypatch.setattr(api, "OpenAIJudge", factory)
    with TestClient(api.create_app()) as client:
        response = client.post(URL, json={"question": QUESTION}, headers={
            "Authorization": "Bearer client-key",
        })
    factory.assert_called_once_with("gpt-5.4-mini", "server-key")
    provider.assess.assert_called_once_with(answer, citation["quote"])
    assert response.status_code == 200
    assert response.json()["verdict"] == verdict and response.json()["reason"] == reason
    assert "server-key" not in response.text and "client-key" not in response.text


@pytest.mark.parametrize("body, verdict", [
    ({"question": "Where are the orchids?"}, "no_evidence"),
    ({"question": QUESTION, "category": "private_diary"}, "blocked"),
])
def test_local_decisions_skip_configuration_and_provider(monkeypatch, body, verdict):
    monkeypatch.setattr(api, "getenv", lambda *args: pytest.fail("Read credentials"))
    monkeypatch.setattr(api, "OpenAIJudge", lambda *args: pytest.fail("Created a provider"))
    with TestClient(api.create_app()) as client:
        response = client.post(URL, json=body)
    assert response.status_code == 200
    result = response.json()
    assert result["verdict"] == verdict and result["reason"]
    assert result["answer"] is None
    assert result["retrieved"] == result["citations"] == []


@pytest.mark.parametrize("answer,citations,verdict", [
    (None, [], "abstained"),
    ("Thyme", [], "missing_evidence"),
    ("Thyme", [EXAMPLE["generation"]["citations"][1]], "not_retrieved"),
    ("Mint", [{"source_id": "balcony-log", "line": 1, "quote": "Mint"}], "invalid_quote"),
])
def test_citation_gate_skips_assessment(provider, answer, citations, verdict):
    provider.generate.return_value = GeneratedAnswer(answer=answer, citations=citations)
    with TestClient(api.create_app(lambda: provider)) as client:
        response = client.post(URL, json={"question": QUESTION, "top_k": 1})
    assert response.status_code == 200
    result = response.json()
    assert result["verdict"] == verdict and result["reason"]
    assert result["answer"] == answer and result["citations"] == citations
    assert [p["source_id"] for p in result["retrieved"]] == ["balcony-log"]
    provider.assess.assert_not_called()


@pytest.mark.parametrize("payload", [
    {}, {"question": " \t\n"}, {"question": 1}, {"question": "x" * 2001},
    {"question": QUESTION, "category": "other"},
    *[{"question": QUESTION, "top_k": k} for k in (0, 6, True, "2")],
    *[{"question": QUESTION, field: "/private/test-only"} for field in (
        "model", "sources", "report_dir", "api_key", "base_url",
    )],
])
def test_invalid_body_is_rejected_before_provider_without_echoing_input(payload):
    with TestClient(api.create_app(lambda: pytest.fail("Created a provider"))) as client:
        response = client.post(URL, json=payload)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid evaluation request."}


def test_malformed_json_and_query_parameters_cannot_override_settings():
    with TestClient(api.create_app(lambda: pytest.fail("Created a provider"))) as client:
        malformed = client.post(URL, content=b'{"question":"test-only"', headers={
            "Content-Type": "application/json",
        })
        override = client.post(URL, params={"api_key": "test-only"}, json={"question": QUESTION})
    for response in (malformed, override):
        assert response.status_code == 422
        assert "test-only" not in response.text


def test_unreadable_body_is_a_client_error():
    with TestClient(api.create_app(lambda: pytest.fail("Created a provider"))) as client:
        response = client.post(
            URL, content=b"\x80test-only", headers={"Content-Type": "application/json"},
        )
    assert response.status_code == 400
    assert "test-only" not in response.text


def test_only_server_configuration_can_enable_generation(monkeypatch):
    monkeypatch.setattr(api, "getenv", lambda *args: " ")
    with TestClient(api.create_app()) as client:
        response = client.post(URL, json={"question": QUESTION}, headers={
            "Authorization": "Bearer test-only",
        })
    assert response.status_code == 503
    assert response.json() == {"detail": "Provider is not configured."}


def test_timeout_in_real_adapter_is_a_gateway_error(monkeypatch):
    monkeypatch.setattr(api, "getenv", lambda *args: "test-only")
    transport = Mock(side_effect=TimeoutError("private /local/path"))
    monkeypatch.setattr(openai_judge, "HTTPSConnection", transport)
    with TestClient(api.create_app()) as client:
        transport.assert_not_called()
        response = client.post(URL, json={"question": QUESTION})
    transport.assert_called_once_with("api.openai.com", timeout=30)
    assert response.status_code == 502
    assert response.json() == {"detail": "Provider failed during generation."}


def test_assessment_failure_does_not_leak_details_or_claim_a_verdict(provider):
    provider.assess.side_effect = AssessmentError("raw provider response /local/path test-only")
    with TestClient(api.create_app(lambda: provider)) as client:
        response = client.post(URL, json={"question": QUESTION})
    assert response.status_code == 502
    assert response.json() == {"detail": "Provider failed during assessment."}


def test_unexpected_error_has_a_generic_message(provider):
    provider.generate.side_effect = RuntimeError("private /local/path test-only")
    with TestClient(api.create_app(lambda: provider), raise_server_exceptions=False) as client:
        response = client.post(URL, json={"question": QUESTION})
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error."}
