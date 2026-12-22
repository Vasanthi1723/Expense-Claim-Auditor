"""Groq tests. A fake server answers, so no key or credit is used."""

import base64
import io
import json
from datetime import date

import httpx
import pytest
from PIL import Image

from core import extractor, groq_reader
from core.database import load_default_policy
from core.extractor import ExtractionError, ProviderError, extract_receipt, get_warnings
from core.models import Category, ItemKind, Outcome
from core.prompts import EXTRACTION_PROMPT
from core.rules import check_claims
from tests.test_extractor import make_answer, make_file, make_image, no_real_settings  # noqa: F401

KEY = "test-groq-key"


def make_pdf(pages=1):
    images = [Image.open(io.BytesIO(make_image(text=f"Page {n}"))) for n in range(pages)]
    output = io.BytesIO()
    images[0].save(output, "PDF", save_all=True, append_images=images[1:])
    return output.getvalue()


def good_reply(answer=None, **choice):
    text = answer if isinstance(answer, str) else json.dumps(answer or make_answer())
    return httpx.Response(200, json={"choices": [
        {"message": {"content": text}, "finish_reason": "stop", **choice}]})


def error_reply(code, message="", **headers):
    return httpx.Response(code, json={"error": {"message": message}},
                          headers={k.replace("_", "-"): v for k, v in headers.items()})


@pytest.fixture
def waits(monkeypatch):
    seconds = []
    monkeypatch.setattr(groq_reader.time, "sleep", seconds.append)
    return seconds


@pytest.fixture
def groq(monkeypatch, waits):
    """Choose Groq's replies, in order. Returns the list of requests received."""
    monkeypatch.setattr(extractor.st, "secrets", {"GROQ_API_KEY": KEY})
    real_client = httpx.Client

    def start(*replies):
        remaining, requests = list(replies), []

        def handler(request):
            requests.append(request)
            reply = remaining.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        monkeypatch.setattr(groq_reader.httpx, "Client", lambda **options: real_client(
            transport=httpx.MockTransport(handler)))
        return requests
    return start


def extract(data=None, **options):
    return extract_receipt(make_file(data), "Asha Rao", submitted_on=date(2026, 12, 20), **options)


def get_error(**options):
    with pytest.raises(ExtractionError) as caught:
        extract(**options)
    return str(caught.value)


def images_in(request):
    content = json.loads(request.content)["messages"][1]["content"]
    urls = [part["image_url"]["url"] for part in content if part["type"] == "image_url"]
    assert all(url.startswith("data:image/jpeg;base64,") for url in urls)
    return [Image.open(io.BytesIO(base64.b64decode(url.split(",")[1]))) for url in urls]


# ---------- Good receipts ----------

@pytest.mark.parametrize("data", [make_image("PNG"), make_image("JPEG"), make_pdf()],
                         ids=["png", "jpg", "pdf"])
def test_every_file_type_is_sent_as_an_image(groq, data):
    requests = groq(good_reply())
    receipt = extract(data)
    assert (receipt.vendor, receipt.bill_number, receipt.total_amount) == (
        "Spice Courtyard", "SC-778", 525)
    assert receipt.category == Category.MEAL
    assert len(images_in(requests[0])) == 1


def test_request_reuses_the_prompt_and_receipt_fields(groq, monkeypatch):
    monkeypatch.setattr(extractor.st, "secrets", {"GROQ_API_KEY": KEY, "GROQ_MODEL": "my/model"})
    requests = groq(good_reply())
    extract(employee_note="Client lunch")
    body = json.loads(requests[0].content)
    assert requests[0].headers["authorization"] == f"Bearer {KEY}"
    assert body["model"] == "my/model"
    assert body["messages"][0]["content"] == EXTRACTION_PROMPT
    assert "Client lunch" in body["messages"][1]["content"][0]["text"]
    schema = body["response_format"]["json_schema"]["schema"]
    assert set(schema["required"]) == set(extractor.GeminiAnswer.model_fields)
    assert schema["additionalProperties"] is False
    fields = schema["properties"]
    assert fields["vendor"] == {"type": ["string", "null"]}
    assert fields["category"]["enum"] == [*[c.value for c in Category], None]
    assert fields["line_items"]["items"] == {
        "type": "object", "required": ["description", "amount", "kind"],
        "additionalProperties": False,
        "properties": {"description": {"type": "string"}, "amount": {"type": ["number", "null"]},
                       "kind": {"type": ["string", "null"],
                                "enum": [*[k.value for k in ItemKind], None]}}}
    # Groq refuses these, which a live test showed
    assert "anyOf" not in json.dumps(schema) and "$ref" not in json.dumps(schema)


def test_default_model_is_used_when_none_is_set(groq):
    requests = groq(good_reply())
    extract()
    assert json.loads(requests[0].content)["model"] == "qwen/qwen3.8-27b"


def test_telugu_and_hindi_are_kept(groq):
    groq(good_reply(make_answer(vendor="శ్రీ సాయి ట్రావెల్స్", amount_in_words="पाँच सौ पच्चीस")))
    receipt = extract()
    assert (receipt.vendor, receipt.amount_in_words) == ("శ్రీ సాయి ట్రావెల్స్", "पाँच सौ पच्चीस")


def test_all_pdf_pages_are_sent(groq):
    requests = groq(good_reply())
    extract(make_pdf(3))
    assert len(images_in(requests[0])) == 3


# ---------- The same checks as Gemini ----------

def test_unreadable_total_is_never_guessed(groq):
    groq(good_reply(make_answer(total_amount=525, unreadable_fields=["total_amount"])))
    receipt = extract()
    assert receipt.total_amount is None
    assert "total amount" in get_warnings(receipt)[0]
    assert check_claims([receipt], load_default_policy())[0].outcome == Outcome.NEEDS_INFO


def test_invalid_value_is_dropped(groq):
    groq(good_reply(make_answer(expense_date="09/12/2026")))
    receipt = extract()
    assert receipt.expense_date is None and "expense_date" in receipt.unreadable_fields


@pytest.mark.parametrize("reply, message", [
    (good_reply(make_answer(readability="unreadable")), "too blurry"),
    (good_reply(make_answer(is_receipt=False)), "not look like a receipt"),
    (good_reply("not json"), "incomplete"),
    (good_reply('{"vendor": "Sp', finish_reason="length"), "incomplete"),
    (httpx.Response(200, json={"choices": []}), "incomplete"),
    (httpx.Response(200, text="oops"), "incomplete"),
])
def test_unusable_answers_are_explained(groq, reply, message):
    groq(reply)
    assert message in get_error()


# ---------- PDF problems ----------

def test_long_pdf_is_refused_not_cut_short(groq):
    requests = groq()
    assert "4 pages" in get_error(data=make_pdf(4))
    assert requests == []


def test_damaged_pdf(groq):
    requests = groq()
    assert "could not be opened" in get_error(data=b"%PDF-1.7 broken")
    assert requests == []


# ---------- Groq errors ----------

@pytest.mark.parametrize("code, text, message", [
    (401, "Invalid key", "GROQ_API_KEY"), (404, "No model", "GROQ_MODEL"),
    (413, "Too large", "too large"), (400, "json_validate_failed", "incomplete"),
    (400, "Bad image", "could not read this file"),
])
def test_errors_are_explained_without_retrying(groq, waits, code, text, message):
    requests = groq(error_reply(code, text))
    assert message in get_error()
    assert len(requests) == 1 and waits == []


def test_temporary_limit_is_retried(groq, waits):
    requests = groq(error_reply(429, "tokens per minute (TPM)", retry_after="3"), good_reply())
    assert extract().vendor == "Spice Courtyard"
    assert len(requests) == 2 and waits == [3]


def test_long_wait_is_left_to_the_user(groq, waits):
    requests = groq(error_reply(429, "tokens per minute (TPM)", retry_after="40"))
    assert "Wait a minute" in get_error()
    assert len(requests) == 1 and waits == []


def test_daily_limit_is_never_retried(groq):
    requests = groq(error_reply(429, "requests per day (RPD)", retry_after="2"))
    assert "quota has been reached" in get_error()
    assert len(requests) == 1


def test_busy_service_is_retried_then_explained(groq):
    requests = groq(*[error_reply(503)] * 3)
    assert "not available" in get_error()
    assert len(requests) == 3


@pytest.mark.parametrize("error, message", [
    (httpx.ReadTimeout("slow"), "too long"), (httpx.ConnectError("offline"), "internet")])
def test_connection_problems(groq, error, message):
    groq(error)
    assert message in get_error()


@pytest.mark.parametrize("code", [400, 401, 404, 413, 429])
def test_key_and_private_details_are_not_shown(groq, code):
    groq(error_reply(code, f"secret-organisation {KEY}", retry_after="60"))
    message = get_error()
    assert KEY not in message and "secret-organisation" not in message


# ---------- Choosing a provider ----------

BOTH = {"GEMINI_API_KEY": "g", "GROQ_API_KEY": "q"}


@pytest.mark.parametrize("settings, requested, expected", [
    ({}, None, ["gemini"]),
    ({"GROQ_API_KEY": "q"}, None, ["groq"]),
    (BOTH, None, ["gemini", "groq"]),
    ({**BOTH, "EXTRACTION_PROVIDER": "Groq"}, None, ["groq", "gemini"]),
    ({"GROQ_API_KEY": "q", "GEMINI_API_KEY": "paste-your-key-here"}, None, ["groq"]),
    (BOTH, "groq", ["groq"]),
])
def test_provider_order(monkeypatch, settings, requested, expected):
    monkeypatch.setattr(extractor.st, "secrets", settings)
    assert extractor._choose_providers(requested) == expected


def test_unknown_provider_is_explained(monkeypatch):
    monkeypatch.setattr(extractor.st, "secrets", {"EXTRACTION_PROVIDER": "other"})
    assert "gemini or groq" in get_error()


def test_missing_groq_key_is_explained():
    assert "Groq API key is not set" in get_error(provider="groq")


@pytest.fixture
def two_providers(monkeypatch):
    """Groq first, with Gemini as the backup. Returns the names that were asked."""
    monkeypatch.setattr(extractor.st, "secrets", {**BOTH, "EXTRACTION_PROVIDER": "groq"})

    def start(**answers):
        asked = []

        def make(name):
            def ask(*args):
                asked.append(name)
                if isinstance(answers[name], Exception):
                    raise answers[name]
                return json.dumps(answers[name])
            return ask
        monkeypatch.setattr(extractor, "_ask_groq", make("groq"))
        monkeypatch.setattr(extractor, "_ask_gemini", make("gemini"))
        return asked
    return start


def test_backup_is_used_when_the_first_is_unavailable(two_providers):
    asked = two_providers(groq=ProviderError("busy"), gemini=make_answer())
    assert extract().vendor == "Spice Courtyard"
    assert asked == ["groq", "gemini"]


def test_first_error_is_shown_when_both_fail(two_providers):
    two_providers(groq=ProviderError("Groq is busy"), gemini=ProviderError("Gemini is busy"))
    assert get_error() == "Groq is busy"


@pytest.mark.parametrize("answer", [
    make_answer(readability="unreadable"), ExtractionError("Bad file")])
def test_backup_is_not_used_for_a_bad_receipt(two_providers, answer):
    asked = two_providers(groq=answer, gemini=make_answer())
    get_error()
    assert asked == ["groq"]
