"""Sends a receipt to Groq, as an alternative to Gemini. Owner: Member 1.

This file only talks to Groq. extractor.py supplies the instructions and checks
every value in the answer, exactly as it does for Gemini.
"""

import base64
import io
import time

import httpx
import pypdfium2 as pdfium

URL = "https://api.groq.com/openai/v1/chat/completions"
MAX_PAGES = 3  # Groq accepts up to 3 images for this model
PAGE_SCALE = 2.5  # About 180 dots per inch, which keeps small print readable
MAX_ANSWER_TOKENS = 3000
WAITS = [2, 4]  # Seconds to wait before each retry of a temporary problem
LONGEST_WAIT = 10  # If Groq asks for a longer wait, tell the user instead


class GroqError(Exception):
    """A problem with a message that is safe to show the user.

    try_another is True if a different provider might be able to help.
    """

    def __init__(self, message: str, try_another: bool = True):
        super().__init__(message)
        self.try_another = try_another


# ---------- Preparing the request ----------

def pdf_to_images(data: bytes) -> list[bytes]:
    """Turn each PDF page into a JPEG, because Groq cannot open PDFs."""
    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError:
        raise GroqError("This PDF could not be opened. It may be damaged or password-protected.",
                        try_another=False) from None
    try:
        if len(pdf) > MAX_PAGES:  # Never skip pages without telling the user
            raise GroqError(f"This PDF has {len(pdf)} pages. Groq can read up to {MAX_PAGES}.")
        images = []
        for page in pdf:
            output = io.BytesIO()
            page.render(scale=PAGE_SCALE).to_pil().convert("RGB").save(output, "JPEG", quality=92)
            images.append(output.getvalue())
        return images
    except pdfium.PdfiumError:
        raise GroqError("This PDF is damaged. Please try another file.",
                        try_another=False) from None
    finally:
        pdf.close()


def simplify_schema(schema: dict, definitions: dict | None = None) -> dict:
    """Rewrite the answer format in the simpler style that Groq accepts.

    Groq needs every field to be required, no extra fields, and "text or null"
    written as one type instead of as two separate choices.
    """
    definitions = definitions or schema.get("$defs", {})
    if "$ref" in schema:  # Replace a link with the format it points to
        return simplify_schema(definitions[schema["$ref"].split("/")[-1]], definitions)

    if "anyOf" in schema:  # Our models only use this for "a value or null"
        options = [simplify_schema(option, definitions) for option in schema["anyOf"]]
        value = next(option for option in options if option["type"] != "null")
        value["type"] = [value["type"], "null"]
        if "enum" in value:
            value["enum"] = [*value["enum"], None]
        return value

    result = {key: schema[key] for key in ("type", "enum", "format") if key in schema}
    if schema["type"] == "array":
        result["items"] = simplify_schema(schema["items"], definitions)
    if schema["type"] == "object":
        result["properties"] = {name: simplify_schema(field, definitions)
                                for name, field in schema["properties"].items()}
        result["required"] = list(result["properties"])
        result["additionalProperties"] = False
    return result


def _build_request(images: list[bytes], model: str, instructions: str, note: str,
                   schema: dict) -> dict:
    content = [{"type": "text", "text": note}]
    for image in images:
        encoded = base64.b64encode(image).decode()
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}})
    return {
        "model": model,
        "messages": [{"role": "system", "content": instructions},
                     {"role": "user", "content": content}],
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "receipt", "strict": True, "schema": simplify_schema(schema)}},
        "temperature": 0,
        "reasoning_effort": "none",  # Copying text needs no long reasoning
        "max_completion_tokens": MAX_ANSWER_TOKENS,
    }


# ---------- Calling Groq ----------

def _error_text(response: httpx.Response) -> str:
    """Groq's own error text. Used to choose a message, but never shown."""
    try:
        return str(response.json()["error"]).lower()
    except (ValueError, KeyError, TypeError):
        return ""


def _is_daily_limit(response: httpx.Response) -> bool:
    text = _error_text(response)
    return any(word in text for word in ("per day", "(rpd)", "(tpd)"))


def _seconds_to_wait(response: httpx.Response) -> float:
    try:
        return float(response.headers.get("retry-after", 0))
    except ValueError:
        return 0


def _can_retry(response: httpx.Response) -> bool:
    if response.status_code == 429:
        return not _is_daily_limit(response) and _seconds_to_wait(response) <= LONGEST_WAIT
    return response.status_code == 498 or response.status_code >= 500


def _explain_error(response: httpx.Response) -> GroqError:
    code, text = response.status_code, _error_text(response)
    if code in (401, 403):
        return GroqError("Groq did not accept the API key. Check GROQ_API_KEY.")
    if code == 404:
        return GroqError("The Groq model was not found. Check GROQ_MODEL.")
    if code == 413:
        return GroqError("This receipt is too large for your Groq plan. Try a file with fewer pages.")
    if code == 429 and _is_daily_limit(response):
        return GroqError("The available Groq API quota has been reached. Try again after the "
                         "quota resets, or check your usage in the Groq Console.")
    if code == 429:
        return GroqError("Groq is receiving too many requests. Wait a minute and try again.")
    if code == 400 and "json_validate" in text:
        return GroqError("Groq returned an incomplete answer. Please try again.")
    if code in (400, 422):
        return GroqError("Groq could not read this file. Please try another photo.")
    return GroqError("Groq is not available right now. Please try again shortly.")


def ask_groq(data: bytes, mime_type: str, api_key: str, model: str, instructions: str,
             note: str, schema: dict, timeout: float) -> str:
    """Send the receipt to Groq and return its JSON text."""
    images = pdf_to_images(data) if mime_type == "application/pdf" else [data]
    request = _build_request(images, model, instructions, note, schema)

    try:
        with httpx.Client(timeout=timeout) as client:
            for wait in [*WAITS, None]:  # None marks the last try
                response = client.post(URL, json=request,
                                       headers={"Authorization": f"Bearer {api_key}"})
                if response.status_code == 200:
                    break
                if wait is None or not _can_retry(response):
                    raise _explain_error(response)
                time.sleep(max(wait, _seconds_to_wait(response)))
    except httpx.TimeoutException as error:
        raise GroqError("Groq took too long to answer. Please try again.") from error
    except httpx.HTTPError as error:
        raise GroqError(
            "Could not reach Groq. Check your internet connection and try again.") from error

    try:
        choice = response.json()["choices"][0]
        text = choice["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise GroqError("Groq returned an incomplete answer. Please try again.") from None
    if not text or choice.get("finish_reason") == "length":
        raise GroqError("Groq returned an incomplete answer. Please try again.")
    return text
