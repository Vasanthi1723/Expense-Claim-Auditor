"""Extraction tests. Gemini's answers are faked, so no key or credit is used."""

import io
import json
from datetime import date

import httpx
import pytest
from google import genai
from google.genai import errors, types
from PIL import Image, ImageDraw

from core import extractor
from core.database import DATA_FOLDER, load_default_policy
from core.extractor import ExtractionError, extract_receipt, get_warnings
from core.models import Category, ItemKind, Outcome, Receipt
from core.rules import check_claims

CASES = json.loads((DATA_FOLDER / "fake_receipts.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def no_real_settings(monkeypatch):
    """Never use the real keys in secrets.toml, so tests cannot call a real AI."""
    monkeypatch.setattr(extractor.st, "secrets", {})
    for name in ("GEMINI_API_KEY", "GEMINI_MODEL", "GROQ_API_KEY", "GROQ_MODEL",
                 "EXTRACTION_PROVIDER"):
        monkeypatch.delenv(name, raising=False)


def make_image(format="PNG", color="white", text="Bill 101", size=(300, 200)):
    image = Image.new("RGB", size, color)
    ImageDraw.Draw(image).text((20, 20), text, fill="black")
    output = io.BytesIO()
    image.save(output, format)
    return output.getvalue()


def make_file(data=None, name="bill.png"):
    file = io.BytesIO(make_image() if data is None else data)
    file.name = name
    return file


def make_answer(**changes):
    """A complete Gemini answer. Each test changes only what it needs."""
    answer = {name: None for name in extractor.RECEIPT_FIELDS}
    answer.update(
        is_receipt=True, bill_count=1, readability="clear", vendor="Spice Courtyard",
        bill_number="SC-778", expense_date="2026-12-09", category="Meal", city="Hyderabad",
        line_items=[{"description": "Veg thali", "amount": 500}], attendees=[],
        amount_before_gst=500, gst_amount=25, total_amount=525,
        business_purpose="Orion project", unreadable_fields=[],
    )
    answer.update(changes)
    return answer


@pytest.fixture
def gemini(monkeypatch):
    """Replace the Gemini call. Use gemini(answer) to choose what it returns."""
    calls = []

    def set_answer(answer):
        text = answer if isinstance(answer, str) else json.dumps(answer)

        def fake_call(data, mime_type, note):
            calls.append((data, mime_type, note))
            return text
        monkeypatch.setattr(extractor, "_ask_gemini", fake_call)
        return calls
    return set_answer


def extract(**options):
    return extract_receipt(make_file(), "Asha Rao", submitted_on=date(2026, 12, 20), **options)


# ---------- Good receipts ----------

def test_clear_receipt(gemini):
    calls = gemini(make_answer())
    receipt = extract(employee_note="Lunch at site")
    assert isinstance(receipt, Receipt)
    assert (receipt.vendor, receipt.total_amount) == ("Spice Courtyard", 525)
    assert receipt.expense_date == date(2026, 12, 9)
    assert receipt.category == Category.MEAL
    assert (receipt.employee_name, receipt.file_name) == ("Asha Rao", "bill.png")
    assert calls[0][2] == "Lunch at site"
    assert get_warnings(receipt) == []


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["receipt"]["id"])
def test_every_fake_receipt_survives_extraction_unchanged(gemini, case):
    original = Receipt(**case["receipt"])
    fields = original.model_dump(mode="json", include=set(extractor.RECEIPT_FIELDS))
    gemini(make_answer(**fields))
    result = extract().model_dump(mode="json", include=set(extractor.RECEIPT_FIELDS))
    fields["unreadable_fields"].sort()
    assert result == fields


def test_hindi_and_telugu_text_is_kept(gemini):
    gemini(make_answer(vendor="శ్రీ సాయి ట్రావెల్స్", amount_in_words="पाँच सौ पच्चीस रुपये"))
    receipt = extract()
    assert receipt.vendor == "శ్రీ సాయి ట్రావెల్స్"
    assert receipt.amount_in_words == "पाँच सौ पच्चीस रुपये"


def test_each_receipt_gets_its_own_id(gemini):
    gemini(make_answer())
    assert extract().id != extract().id


# ---------- Missing, uncertain and invalid values ----------

def test_missing_amount_is_flagged_and_reaches_the_rules_as_needs_info(gemini):
    gemini(make_answer(total_amount=None, unreadable_fields=["total_amount"], readability="partly"))
    receipt = extract()
    assert receipt.total_amount is None
    assert get_warnings(receipt) == ["The total amount could not be read clearly. Please enter it."]
    assert check_claims([receipt], load_default_policy())[0].outcome == Outcome.NEEDS_INFO


def test_uncertain_value_is_removed_not_trusted(gemini):
    gemini(make_answer(total_amount=525, unreadable_fields=["total_amount"]))
    assert extract().total_amount is None


def test_keys_left_out_by_gemini_become_none(gemini):
    gemini({"vendor": "Spice Courtyard"})
    receipt = extract()
    assert receipt.expense_date is None and receipt.line_items == []
    assert len(get_warnings(receipt)) == 3  # Date, amount and category


@pytest.mark.parametrize("field, bad_value", [
    ("expense_date", "2026-13-45"), ("expense_date", "09/12/2026"), ("category", "Groceries"),
    ("total_amount", "about 500"), ("total_amount", True), ("total_amount", -5),
    ("vendor", 123), ("nights", 1.5), ("breakfast_included", "maybe"), ("attendees", "Rohan"),
])
def test_invalid_value_is_dropped_and_the_rest_is_kept(gemini, field, bad_value):
    gemini(make_answer(**{field: bad_value}))
    receipt = extract()
    assert getattr(receipt, field) in (None, [])
    assert field in receipt.unreadable_fields
    assert receipt.bill_number == "SC-778"


def test_not_a_number_is_treated_as_missing(gemini):
    gemini(json.dumps(make_answer(total_amount=float("nan"))))
    assert extract().total_amount is None


def test_placeholder_text_is_treated_as_missing(gemini):
    gemini(make_answer(bill_number=" N/A ", city=""))
    receipt = extract()
    assert receipt.bill_number is None and receipt.city is None


def test_bad_line_items_are_kept_for_review(gemini):
    gemini(make_answer(line_items=[
        {"description": "Thali", "amount": 500}, {"description": "Juice", "amount": "?"}, "oops"]))
    receipt = extract()
    assert [(x.description, x.amount) for x in receipt.line_items] == [
        ("Thali", 500), ("Juice", None), ("Unreadable line", None)]
    assert "line items" in get_warnings(receipt)[0]


def test_partly_read_lines_from_gemini_reach_the_rules_as_needs_info(gemini):
    gemini(make_answer(readability="partly", unreadable_fields=["line_items"]))
    results = check_claims([extract()], load_default_policy())
    assert [r.outcome for r in results] == [Outcome.NEEDS_INFO]


def test_unknown_unreadable_field_names_are_ignored(gemini):
    gemini(make_answer(unreadable_fields=["logo", 7, "city"]))
    assert extract().unreadable_fields == ["city"]


def test_decisions_from_gemini_are_ignored(gemini):
    gemini(make_answer(outcome="Within policy", status="Approved"))
    receipt = extract()
    assert "status" not in receipt.model_dump() and "outcome" not in receipt.model_dump()
    decision_words = {"outcome", "status", "approved", "allowed_amount"}
    assert not decision_words & set(extractor.GeminiAnswer.model_fields)


# ---------- Files and answers we must refuse ----------

@pytest.mark.parametrize("answer, message", [
    ("", "incomplete"), ("not json", "incomplete"), ('{"vendor": "Sp', "incomplete"),
    ("[]", "incomplete"),
    (make_answer(is_receipt=False), "not look like a receipt"),
    (make_answer(readability="unreadable"), "too blurry"),
    (make_answer(bill_count=3), "3 bills"),
    (make_answer(vendor=None, expense_date=None, total_amount=None), "No vendor"),
])
def test_unusable_answers_give_a_clear_message(gemini, answer, message):
    gemini(answer)
    with pytest.raises(ExtractionError, match=message):
        extract()


@pytest.mark.parametrize("data, message", [
    (b"", "empty"), (b"hello", "JPG, PNG or PDF"), (make_image("GIF"), "JPG, PNG or PDF"),
    (make_image()[:120], "damaged"), (make_image(text=""), "blank"),
    (b"x" * (10 * 1024 * 1024 + 1), "larger than 10 MB"),
], ids=["empty", "text", "gif", "damaged", "blank", "too-large"])
def test_bad_files_are_refused_before_calling_gemini(gemini, data, message):
    calls = gemini(make_answer())
    with pytest.raises(ExtractionError, match=message):
        extract_receipt(make_file(data))
    assert calls == []


@pytest.mark.parametrize("data, expected", [
    (make_image("PNG"), "image/jpeg"), (make_image("JPEG"), "image/jpeg"),
    (b"%PDF-1.7 content", "application/pdf"),
], ids=["png", "jpg", "pdf"])
def test_supported_files(gemini, data, expected):
    calls = gemini(make_answer())
    extract_receipt(make_file(data, name="wrong-name.txt"))
    assert calls[0][1] == expected


def test_large_photo_is_made_smaller():
    data, _ = extractor._prepare_file(make_image("JPEG", size=(4000, 1000)))
    assert Image.open(io.BytesIO(data)).size == (3000, 750)


# ---------- The Gemini call, using the real SDK and a fake server ----------

@pytest.fixture
def server(monkeypatch):
    """Send the real SDK's requests to a function instead of the internet."""
    def start(handler):
        client = genai.Client(api_key="test-key", http_options=types.HttpOptions(
            client_args={"transport": httpx.MockTransport(handler)}))
        monkeypatch.setattr(extractor, "_create_client", lambda: client)
        monkeypatch.setattr(extractor, "_get_setting", lambda name: "")
    return start


def test_request_sent_to_gemini(server):
    requests = []

    def handler(request):
        requests.append(request)
        part = {"text": json.dumps(make_answer())}
        return httpx.Response(200, json={
            "candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}]})

    server(handler)
    assert extract(employee_note="Client lunch").vendor == "Spice Courtyard"

    assert requests[0].url.path.endswith("/models/gemini-3.8-flash:generateContent")
    body = json.loads(requests[0].content)
    assert "Never guess" in body["systemInstruction"]["parts"][0]["text"]
    parts = body["contents"][0]["parts"]
    assert parts[0]["inlineData"]["mimeType"] == "image/jpeg"
    assert "Client lunch" in parts[1]["text"]
    schema = body["generationConfig"]["responseJsonSchema"]
    assert set(extractor.RECEIPT_FIELDS) <= set(schema["required"])


def test_blocked_answer(server):
    server(lambda request: httpx.Response(200, json={"candidates": [{"finishReason": "SAFETY"}]}))
    with pytest.raises(ExtractionError, match="could not process"):
        extract()


@pytest.mark.parametrize("code, text, message", [
    (400, "API key not valid", "API key"), (400, "Bad document", "password-protected"),
    (403, "Denied", "API key"), (404, "No model", "GEMINI_MODEL"),
    (429, "Quota", "usage limit"), (503, "Busy", "not available"),
])
def test_api_errors_are_explained(server, code, text, message):
    server(lambda request: httpx.Response(code, json={"error": {"code": code, "message": text}}))
    with pytest.raises(ExtractionError, match=message):
        extract()


@pytest.mark.parametrize("error, message", [
    (httpx.ReadTimeout("slow"), "too long"), (httpx.ConnectError("offline"), "internet"),
])
def test_connection_problems_are_explained(server, error, message):
    def handler(request):
        raise error
    server(handler)
    with pytest.raises(ExtractionError, match=message):
        extract()


# ---------- API key ----------

@pytest.mark.parametrize("key", ["", "paste-your-key-here"])
def test_missing_key_is_explained(monkeypatch, key):
    monkeypatch.setattr(extractor.st, "secrets", {"GEMINI_API_KEY": key})
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ExtractionError, match="API key is not set"):
        extract()


def test_key_can_come_from_secrets_or_environment(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "from-environment")
    monkeypatch.setattr(extractor.st, "secrets", {})
    assert extractor._get_setting("GEMINI_API_KEY") == "from-environment"
    monkeypatch.setattr(extractor.st, "secrets", {"GEMINI_API_KEY": "from-secrets"})
    assert extractor._get_setting("GEMINI_API_KEY") == "from-secrets"


# ---------- Usage limits ----------

DAILY = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
MINUTE = "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"


def limit_reply(*quota_ids, wait=None, value="99"):
    """A usage-limit reply in the same shape that Google sends."""
    details = [{"violations": [{"quotaId": q, "quotaValue": value} for q in quota_ids]}]
    if wait:
        details.append({"retryDelay": wait})
    return {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                      "message": "Quota exceeded for secret-project", "details": details}}


@pytest.fixture
def waits(monkeypatch):
    """Record the waits instead of really waiting."""
    seconds = []
    monkeypatch.setattr(extractor.time, "sleep", seconds.append)
    return seconds


@pytest.fixture
def replies(monkeypatch, waits):
    """Choose what each Gemini call returns, using a fake client. Returns the calls made."""
    def start(*answers):
        remaining, calls = list(answers), []

        class FakeClient:
            def __enter__(self):
                self.models = self
                return self

            def __exit__(self, *args):
                pass

            def generate_content(self, **request):
                calls.append(request)
                answer = remaining.pop(0)
                if isinstance(answer, dict):
                    raise errors.ClientError(answer["error"]["code"], answer)
                return types.GenerateContentResponse(candidates=[types.Candidate(
                    content=types.Content(parts=[types.Part(text=answer)]))])
        monkeypatch.setattr(extractor, "_create_client", FakeClient)
        monkeypatch.setattr(extractor, "_get_setting", lambda name: "")
        return calls
    return start


def get_error():
    with pytest.raises(ExtractionError) as caught:
        extract()
    return str(caught.value)


def test_temporary_limit_is_retried_and_can_succeed(replies, waits):
    calls = replies(limit_reply(MINUTE, wait="3.5s"), json.dumps(make_answer()))
    assert extract().vendor == "Spice Courtyard"
    assert len(calls) == 2
    assert waits == [3.5]


def test_temporary_limit_stops_after_a_few_tries(replies):
    calls = replies(*[limit_reply(MINUTE)] * 5)
    message = get_error()
    assert "Wait a minute" in message and "quota" not in message
    assert len(calls) == 3


def test_long_wait_is_left_to_the_user(replies, waits):
    calls = replies(limit_reply(MINUTE, wait="45s"))
    assert "Wait a minute" in get_error()
    assert len(calls) == 1 and waits == []


@pytest.mark.parametrize("reply", [
    limit_reply(DAILY, wait="2s"), limit_reply(MINUTE, DAILY), limit_reply(MINUTE, value="0"),
], ids=["daily", "daily-and-minute", "no-quota-at-all"])
def test_exhausted_quota_is_explained_and_never_retried(replies, waits, reply):
    calls = replies(reply)
    message = get_error()
    assert "quota has been reached" in message and "Google AI Studio" in message
    assert "minute" not in message
    assert len(calls) == 1 and waits == []


@pytest.mark.parametrize("details", [None, "text", [], ["text"], [{"violations": "text"}],
                                     [{"violations": ["text"]}], [{"retryDelay": "soon"}]])
def test_unclear_limit_gives_both_suggestions_without_retrying(replies, details):
    reply = limit_reply()
    reply["error"]["details"] = details
    calls = replies(reply)
    message = get_error()
    assert "Wait a minute" in message and "Google AI Studio" in message
    assert len(calls) == 1


def test_other_errors_are_not_treated_as_limits(replies):
    calls = replies({"error": {"code": 404, "status": "NOT_FOUND", "message": "No model"}})
    assert "GEMINI_MODEL" in get_error()
    assert len(calls) == 1


@pytest.mark.parametrize("quota_id", [DAILY, MINUTE, "Other"])
def test_private_error_details_are_not_shown(replies, quota_id):
    replies(*[limit_reply(quota_id)] * 3)
    message = get_error()
    for private in ("secret-project", quota_id, "99", "RESOURCE_EXHAUSTED"):
        assert private not in message


def test_real_sdk_reply_is_understood(server, waits):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(429, json=limit_reply(DAILY, wait="6669s"))
    server(handler)
    assert "quota has been reached" in get_error()
    assert len(requests) == 1


def test_sdk_does_not_retry_usage_limits_itself(monkeypatch):
    options = {}
    monkeypatch.setattr(extractor, "_get_setting", lambda name: "test-key")
    monkeypatch.setattr(extractor.genai, "Client", lambda **given: options.update(given))
    extractor._create_client()
    codes = options["http_options"].retry_options.http_status_codes
    assert 429 not in codes and 503 in codes


# ---------- Kinds of line item ----------

@pytest.mark.parametrize("item, kind", [
    ({"kind": "Alcohol"}, ItemKind.ALCOHOL), ({"kind": "Food"}, ItemKind.FOOD),
    ({"kind": "Groceries"}, ItemKind.OTHER), ({"kind": None}, ItemKind.OTHER),
    ({"kind": 5}, ItemKind.OTHER), ({}, ItemKind.OTHER),
])
def test_missing_or_invalid_kind_becomes_other(gemini, item, kind):
    gemini(make_answer(line_items=[{"description": "Item", "amount": 500, **item}]))
    receipt = extract()
    assert receipt.line_items[0].kind == kind
    assert receipt.unreadable_fields == []


def test_ai_labels_the_item_but_python_decides(gemini):
    gemini(make_answer(line_items=[
        {"description": "Thali", "amount": 300, "kind": "Food"},
        {"description": "Local craft brew", "amount": 200, "kind": "Alcohol"}]))
    policy = load_default_policy()
    outcomes = [r.outcome for r in check_claims([extract()], policy)]
    assert outcomes == [Outcome.WITHIN_POLICY, Outcome.NOT_REIMBURSABLE]
    policy.not_reimbursable_kinds = []
    assert check_claims([extract()], policy)[1].outcome == Outcome.WITHIN_POLICY
