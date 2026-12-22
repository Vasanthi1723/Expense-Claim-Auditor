"""Reads receipts with Gemini or Groq.

What happens to each file:
  1. Check the file (type, size, blank or damaged)
  2. Send it to Gemini or Groq, which returns JSON
  3. Check every value. Anything invalid becomes None, never a guess
  4. Return a Receipt for the user to review

The AI makes no approval decisions. That is the job of rules.py.

Try one receipt from the project folder:
  python -m core.extractor sample_receipts/bill.jpg "Asha Rao" "Employee note"
Add "groq" or "gemini" at the end to test only that provider.
"""

import io
import json
import os
import time
from datetime import date
from typing import Literal
from uuid import uuid4

import httpx
import streamlit as st
from google import genai
from google.genai import errors, types
from PIL import Image, ImageOps
from pydantic import TypeAdapter, ValidationError, create_model

from core.groq_reader import GroqError, ask_groq
from core.models import ItemKind, LineItem, Receipt
from core.prompts import EXTRACTION_PROMPT, build_note_prompt

# To use another model, set GEMINI_MODEL in secrets.toml
DEFAULT_MODEL = "gemini-3.8-flash"
DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"  # To use another, set GROQ_MODEL
MAX_FILE_MB = 10
MAX_IMAGE_SIDE = 3000  # Pixels. Larger photos are slower but no easier to read
TIMEOUT_SECONDS = 60
RATE_LIMIT_WAITS = [2, 4]  # Seconds to wait before each retry of a temporary limit
LONGEST_WAIT = 10  # If Google asks for a longer wait, tell the user instead

# These fields are filled in by the app, so Gemini is not asked for them
APP_FIELDS = {"id", "employee_name", "submitted_on", "employee_note", "file_name", "has_receipt"}
RECEIPT_FIELDS = {name: f for name, f in Receipt.model_fields.items() if name not in APP_FIELDS}
IMPORTANT_FIELDS = ["vendor", "expense_date", "total_amount", "category"]

# The JSON we ask Gemini for. It is built from Receipt, so they always match.
GeminiAnswer = create_model(
    "GeminiAnswer",
    is_receipt=(bool, ...),
    bill_count=(int, ...),
    readability=(Literal["clear", "partly", "unreadable"], ...),
    **{name: (field.annotation, ...) for name, field in RECEIPT_FIELDS.items()},
)


class ExtractionError(Exception):
    """A problem with a message that is safe and helpful to show the user."""


class ProviderError(ExtractionError):
    """The AI service failed, not the receipt, so another provider may work."""


# ---------- Settings ----------

def _get_setting(name: str) -> str:
    """Read a setting from Streamlit secrets, or else an environment variable."""
    try:
        value = st.secrets.get(name, "")
    except (FileNotFoundError, st.errors.StreamlitAPIException):
        value = ""  # There is no secrets file, or it is not valid
    return str(value or os.environ.get(name, "")).strip()


def _get_api_key(provider: str) -> str:
    """Return the key, or "" if it is missing or still the example text."""
    key = _get_setting(f"{provider.upper()}_API_KEY")
    return "" if key == "paste-your-key-here" else key


def _choose_providers(requested: str | None) -> list[str]:
    """Return the providers to try, in order.

    EXTRACTION_PROVIDER chooses the first one. The other is a backup if its key
    is set. If a provider is requested directly, only that one is used.
    """
    chosen = (requested or _get_setting("EXTRACTION_PROVIDER")).lower()
    if chosen and chosen not in ("gemini", "groq"):
        raise ExtractionError("EXTRACTION_PROVIDER must be gemini or groq.")
    if requested:
        return [chosen]
    with_keys = [name for name in ("gemini", "groq") if _get_api_key(name)]
    if not chosen:
        return with_keys or ["gemini"]
    return [chosen] + [name for name in with_keys if name != chosen]


def _create_client() -> genai.Client:
    api_key = _get_api_key("gemini")
    if not api_key:
        raise ProviderError(
            "The Gemini API key is not set. Add GEMINI_API_KEY to .streamlit/secrets.toml.")
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(
        timeout=TIMEOUT_SECONDS * 1000,
        # 429 (usage limit) is not here, because _generate decides if a retry can help
        retry_options=types.HttpRetryOptions(
            attempts=3, http_status_codes=[500, 502, 503, 504]),
    ))


# ---------- Step 1: check the file ----------

def _prepare_file(data: bytes) -> tuple[bytes, str]:
    """Return (data, type) ready for Gemini. Looks at the content, not the name."""
    if not data:
        raise ExtractionError("This file is empty. Please upload it again.")
    if len(data) > MAX_FILE_MB * 1024 * 1024:
        raise ExtractionError(f"This file is larger than {MAX_FILE_MB} MB. Please use a smaller one.")
    if b"%PDF-" in data[:1024]:
        return data, "application/pdf"

    try:
        image = Image.open(io.BytesIO(data), formats=["JPEG", "PNG"])
    except Image.UnidentifiedImageError:
        raise ExtractionError("Please upload a JPG, PNG or PDF file.") from None
    except (OSError, Image.DecompressionBombError):
        raise ExtractionError("This image is damaged or too large. Please take a new photo.") from None

    try:
        image = ImageOps.exif_transpose(image)  # Turn sideways phone photos upright
        if "A" in image.getbands() or "transparency" in image.info:
            image = image.convert("RGBA")
            image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
        image = image.convert("RGB")
        image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    except (OSError, SyntaxError, ValueError):
        raise ExtractionError("This image is damaged. Please take a new photo.") from None

    darkest, lightest = image.convert("L").getextrema()
    if lightest - darkest < 10:
        raise ExtractionError("This image looks blank. Please take a new photo.")

    # Saving a new copy also removes hidden photo details, such as location
    output = io.BytesIO()
    image.save(output, "JPEG", quality=92)
    return output.getvalue(), "image/jpeg"


# ---------- Step 2: ask Gemini or Groq ----------

def _generate(client: genai.Client, **request):
    """Call Gemini. Only a temporary usage limit is tried again."""
    for wait in RATE_LIMIT_WAITS:
        try:
            return client.models.generate_content(**request)
        except errors.APIError as error:
            limit, google_wait = _read_usage_limit(error)
            if limit != "temporary" or google_wait > LONGEST_WAIT:
                raise
            time.sleep(max(wait, google_wait))
    return client.models.generate_content(**request)


def _ask_gemini(data: bytes, mime_type: str, employee_note: str) -> str:
    """Send the file to Gemini and return its JSON text."""
    try:
        with _create_client() as client:
            response = _generate(
                client,
                model=_get_setting("GEMINI_MODEL") or DEFAULT_MODEL,
                contents=[
                    types.Part.from_bytes(data=data, mime_type=mime_type),
                    build_note_prompt(employee_note),
                ],
                config=types.GenerateContentConfig(
                    system_instruction=EXTRACTION_PROMPT,
                    response_mime_type="application/json",
                    response_json_schema=GeminiAnswer.model_json_schema(),
                    thinking_config=types.ThinkingConfig(thinking_level="low"),
                    # We give Gemini no tools, so turn off its tool-calling feature
                    automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                ),
            )
    except errors.APIError as error:
        # Error 400 is usually about the file, unless it is about the key
        is_file_problem = error.code == 400 and "api key" not in str(error).lower()
        kind = ExtractionError if is_file_problem else ProviderError
        raise kind(_explain_api_error(error)) from error
    except httpx.TimeoutException as error:
        raise ProviderError("Gemini took too long to answer. Please try again.") from error
    except httpx.HTTPError as error:
        raise ProviderError(
            "Could not reach Gemini. Check your internet connection and try again.") from error

    if not response.text:
        raise ExtractionError("Gemini could not process this file. Please try another photo.")
    return response.text


def _read_usage_limit(error: errors.APIError) -> tuple[str | None, float]:
    """Return (kind of limit, seconds Google asks us to wait).

    The kind is "temporary", "quota" or "unknown", or None for other errors.
    Google names the limit in its reply, for example "...PerDayPerProject...".
    """
    if error.code != 429 and error.status != "RESOURCE_EXHAUSTED":
        return None, 0

    reply = error.details if isinstance(error.details, dict) else {}
    reply = reply.get("error", reply)
    details = reply.get("details") if isinstance(reply, dict) else None
    names, wait, no_quota = "", 0.0, False
    for detail in details if isinstance(details, list) else []:
        if not isinstance(detail, dict):
            continue
        violations = detail.get("violations")
        for violation in violations if isinstance(violations, list) else []:
            if isinstance(violation, dict):
                names += str(violation.get("quotaId", "")).lower() + " "
                no_quota = no_quota or str(violation.get("quotaValue")) == "0"
        try:
            wait = max(wait, float(str(detail.get("retryDelay", "0")).removesuffix("s")))
        except ValueError:
            pass  # The wait is not a number, so ignore it

    # Check the daily limit first, because both limits can be reached together
    if no_quota or "perday" in names or "permonth" in names:
        return "quota", wait
    if "perminute" in names or "persecond" in names:
        return "temporary", wait
    return "unknown", wait


def _explain_api_error(error: errors.APIError) -> str:
    if error.code in (401, 403) or "api key" in str(error).lower():
        return "Gemini did not accept the API key. Check GEMINI_API_KEY."
    if error.code == 404:
        return "The Gemini model was not found. Check GEMINI_MODEL."
    limit, _ = _read_usage_limit(error)
    if limit == "temporary":
        return "Gemini is receiving too many requests. Wait a minute and try again."
    if limit == "quota":
        return ("The available Gemini API quota has been reached. Try again after the quota "
                "resets, or check your usage in Google AI Studio.")
    if limit == "unknown":
        return ("A Gemini usage limit has been reached. Wait a minute and try again. If it "
                "still fails, check your quota in Google AI Studio.")
    if error.code == 400:
        return "Gemini could not open this file. It may be damaged or password-protected."
    return "Gemini is not available right now. Please try again shortly."


def _ask_groq(data: bytes, mime_type: str, employee_note: str) -> str:
    """Send the file to Groq, with the same instructions as Gemini."""
    api_key = _get_api_key("groq")
    if not api_key:
        raise ProviderError(
            "The Groq API key is not set. Add GROQ_API_KEY to .streamlit/secrets.toml.")
    try:
        return ask_groq(
            data, mime_type, api_key=api_key,
            model=_get_setting("GROQ_MODEL") or DEFAULT_GROQ_MODEL,
            instructions=EXTRACTION_PROMPT, note=build_note_prompt(employee_note),
            schema=GeminiAnswer.model_json_schema(), timeout=TIMEOUT_SECONDS)
    except GroqError as error:
        kind = ProviderError if error.try_another else ExtractionError
        raise kind(str(error)) from error


def _ask_ai(data: bytes, mime_type: str, employee_note: str, provider: str | None) -> str:
    """Ask each provider in turn, until one answers."""
    first_error = None
    for name in _choose_providers(provider):
        ask = _ask_groq if name == "groq" else _ask_gemini
        try:
            return ask(data, mime_type, employee_note)
        except ProviderError as error:
            first_error = first_error or error
    raise first_error


# ---------- Step 3: check every value ----------

def _parse_answer(text: str) -> dict:
    try:
        # NaN and Infinity are not real amounts, so treat them as missing
        answer = json.loads(text, parse_constant=lambda _: None)
    except json.JSONDecodeError:
        answer = None
    if not isinstance(answer, dict):
        raise ExtractionError("The AI returned an incomplete answer. Please try again.")
    return answer


def _check_file_answers(answer: dict) -> None:
    """Stop if the file is not one readable receipt."""
    if answer.get("is_receipt") is False:
        raise ExtractionError("This does not look like a receipt. Please check the file.")
    if answer.get("readability") == "unreadable":
        raise ExtractionError(
            "This receipt is too blurry to read. Please take a new photo in good light.")
    bill_count = answer.get("bill_count")
    if isinstance(bill_count, int) and bill_count > 1:
        raise ExtractionError(
            f"This file seems to contain {bill_count} bills. Please upload one bill at a time.")


def _matches_type(value, annotation) -> bool:
    try:
        TypeAdapter(annotation).validate_json(json.dumps(value), strict=True)
        return True
    except ValidationError:
        return False


def _clean_text(value):
    """Treat blank text, and words such as "N/A", as missing."""
    if isinstance(value, str):
        value = value.strip()
        if value.lower() in ("", "null", "none", "n/a", "na", "unknown", "unreadable"):
            return None
    return value


def _clean_line_items(items) -> tuple[list[dict], bool]:
    """Keep every line we can. Returns (lines, whether there was a problem)."""
    if not isinstance(items, list):
        return [], items is not None
    lines, problem = [], False
    for item in items:
        description = _clean_text(item.get("description")) if isinstance(item, dict) else None
        amount = item.get("amount") if isinstance(item, dict) else None
        if not _matches_type(amount, float | None):
            amount, problem = None, True
        if not isinstance(description, str):
            description, problem = "Unreadable line", True
        # If the kind is missing or not one of ours, a person must choose it
        kind = item.get("kind") if isinstance(item, dict) else None
        if not _matches_type(kind, ItemKind):
            kind = ItemKind.OTHER
        lines.append(LineItem(description=description, amount=amount, kind=kind).model_dump())
    return lines, problem


def _clean_values(answer: dict) -> dict:
    """Return only valid values. Invalid or uncertain ones are listed as unreadable."""
    reported = answer.get("unreadable_fields")
    reported = reported if isinstance(reported, list) else []
    unreadable = {name for name in reported if isinstance(name, str) and name in RECEIPT_FIELDS}

    values = {}
    for name, field in RECEIPT_FIELDS.items():
        if name == "unreadable_fields":
            continue
        value = _clean_text(answer.get(name))

        if name == "line_items":
            values[name], problem = _clean_line_items(value)
            if problem:
                unreadable.add(name)
            continue
        if name == "attendees" and isinstance(value, list):
            value = [person for person in map(_clean_text, value) if person is not None]

        if value is None or name in unreadable:
            continue  # Receipt uses its own default: None or an empty list
        is_negative = (name in ("total_amount", "amount_before_gst", "gst_amount", "nights",
                                "trip_nights")
                       and isinstance(value, (int, float)) and value < 0)
        if is_negative or not _matches_type(value, field.annotation):
            unreadable.add(name)
            continue
        values[name] = value

    values["unreadable_fields"] = sorted(unreadable)
    return values


# ---------- The functions other files use ----------

def extract_receipt(file, employee_name: str = "", employee_note: str = "",
                    submitted_on: date | None = None, provider: str | None = None) -> Receipt:
    """Turn one file uploaded in Streamlit into a Receipt.

    Raises ExtractionError, with a message to show the user, if it cannot.
    """
    data, mime_type = _prepare_file(file.getvalue())
    answer = _parse_answer(_ask_ai(data, mime_type, employee_note, provider))
    _check_file_answers(answer)
    values = _clean_values(answer)

    if not any(values.get(name) for name in ("vendor", "expense_date", "total_amount")):
        raise ExtractionError(
            "No vendor, date or amount could be read. Please take a clearer photo.")

    return Receipt(
        id=uuid4().hex[:8],
        employee_name=employee_name,
        employee_note=employee_note,
        submitted_on=submitted_on or date.today(),
        file_name=getattr(file, "name", None),
        **values,
    )


def get_warnings(receipt: Receipt) -> list[str]:
    """List what the user should check before the policy rules run."""
    warnings = []
    for name in RECEIPT_FIELDS:
        label = name.replace("_", " ").replace("gstin", "GSTIN").replace("gst", "GST")
        is_empty = getattr(receipt, name) in (None, [])
        if name == "vendor" and not receipt.has_receipt:
            continue  # Small claims without a receipt do not need a vendor
        if name == "line_items" and name in receipt.unreadable_fields:
            warnings.append("Some line items could not be read clearly. Please check them.")
        elif is_empty and name in receipt.unreadable_fields:
            warnings.append(f"The {label} could not be read clearly. Please enter it.")
        elif is_empty and name in IMPORTANT_FIELDS:
            warnings.append(f"The {label} was not found. Please enter it.")
    return warnings


def _try_one_receipt(path: str, employee_name: str = "Test Employee", note: str = "",
                     provider: str | None = None) -> None:
    """Used by the command at the top of this file."""
    from core.database import load_default_policy
    from core.rules import check_claims

    with open(path, "rb") as opened:
        file = io.BytesIO(opened.read())
    file.name = os.path.basename(path)
    receipt = extract_receipt(file, employee_name, note, provider=provider)

    print("\nWHAT THE AI READ\n" + receipt.model_dump_json(indent=2))
    print("\nPLEASE CHECK\n" + ("\n".join(get_warnings(receipt)) or "Nothing was flagged"))
    print("\nWHAT THE PYTHON RULES DECIDED")
    for result in check_claims([receipt], load_default_policy()):
        line = "Whole bill"
        if result.line_index is not None:
            line = receipt.line_items[result.line_index].description
        print(f"{line}: {result.outcome.value} {result.policy_ref} - {result.reason}")


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")  # Lets Windows print Hindi and Telugu
    if len(sys.argv) < 2:
        sys.exit('Use: python -m core.extractor sample_receipts/bill.jpg "Employee name" "Note" groq')
    try:
        _try_one_receipt(*sys.argv[1:5])
    except (ExtractionError, OSError) as problem:
        sys.exit(f"Problem: {problem}")
