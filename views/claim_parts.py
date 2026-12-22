"""Parts of a claim that employees and accountants both use.

What each person may see or change is decided in core/access.py, not here.
"""

import threading
from datetime import date, datetime
from pathlib import Path
from textwrap import shorten

import pandas as pd
import pypdfium2 as pdfium
import streamlit as st
from pydantic import ValidationError

from core.access import (
    AccessError, ClaimEvent, ClaimRecord, NotAllowed, correct_receipt, get_claim, get_receipt_file,
    list_events, remove_receipt,
)
from core.auth import Role, User
from core.models import Claim, ClaimStatus, Receipt
from views.receipt import apply_values, confirm_unreadable, show_inputs
from views.shared import field_label, money, plain, set_message
from views.theme import card, page_header, show_steps, split, trail

STEPS = ["Upload the receipt", "The AI reads and saves it", "Check the details",
         "An accountant decides"]
FILE_TYPES = {"application/pdf": "PDF", "image/png": "PNG picture", "image/jpeg": "JPG picture"}
PDF_PAGES_SHOWN = 3
ROWS_AT_ONCE = 25
PDF_LOCK = threading.Lock()  # The PDF reader can only do one thing at a time

# These are shown in their own way, or are not useful to a person
HIDDEN_FIELDS = {"id", "employee_name", "line_items", "unreadable_fields", "has_receipt"}


# ---------- Which claim is open ----------

def open_claim(record: ClaimRecord, receipt_id: str | None = None) -> None:
    """Open a claim, or one of its receipts for correcting.

    The version is remembered, so a change made by someone else is noticed.
    """
    st.session_state.open_claim = (record.claim.id, record.version)
    st.session_state.editing = receipt_id


def close_claim() -> None:
    st.session_state.pop("open_claim", None)
    st.session_state.pop("editing", None)


def load_open_claim(database: Path, user: User) -> ClaimRecord | None:
    """Return the open claim. Asks the person to reload if somebody changed it."""
    if "open_claim" not in st.session_state:
        return None
    claim_id, version = st.session_state.open_claim
    try:
        record = get_claim(database, user, claim_id)
    except NotAllowed as error:
        close_claim()
        st.error(str(error))
        return None
    if record.version != version:
        page_header(f"Claim for {month_name(record.claim)}", "This claim has changed.")
        st.warning("This claim was updated while you had it open. Changes you had not saved were "
                   "not kept.", icon=":material/sync:")
        st.button("Load the latest version", type="primary", on_click=open_claim, args=(record,))
        st.stop()
    return record


def find_open_receipt(record: ClaimRecord) -> Receipt | None:
    """Return the receipt that is open for correcting."""
    return next((r for r in record.claim.receipts if r.id == st.session_state.get("editing")), None)


# ---------- Parts of the screen ----------

def month_name(claim: Claim) -> str:
    return datetime.strptime(claim.month, "%Y-%m").strftime("%B %Y")


def claim_number(claim: Claim) -> str:
    """A short number for the screen. The full ID is still used to open the claim."""
    return f"CLM-{claim.id[:8].upper()}"


def _first_submitted(claim: Claim) -> date:
    return min(receipt.submitted_on for receipt in claim.receipts)


def submitted_day(claim: Claim) -> str:
    """The day the first receipt of the claim was submitted."""
    return _first_submitted(claim).strftime("%d %b %Y")


def newest_first(records: list[ClaimRecord]) -> list[ClaimRecord]:
    """Sort by the day submitted. On the same day, the claim saved last comes first."""
    return sorted(reversed(records), key=lambda r: _first_submitted(r.claim), reverse=True)


def comment_text(claim: Claim, longest: int = 1000) -> str:
    """The accountant's comment as safe markdown, or "" when there is none."""
    if not claim.finance_note:
        return ""
    asked = claim.status == ClaimStatus.INFO_REQUESTED
    label = "The accountant asks:" if asked else "Accountant's comment:"
    note = claim.finance_note
    if len(note) > longest:
        note = shorten(note, longest, placeholder="…")
    return f"**{label}** {plain(note)}"


def show_comment(claim: Claim) -> None:
    if not claim.finance_note:
        return
    if claim.status == ClaimStatus.INFO_REQUESTED:
        st.warning(comment_text(claim), icon=":material/help:")
    else:
        st.info(comment_text(claim), icon=":material/comment:")


def file_size(content: bytes) -> str:
    size = len(content)
    return f"{size / 1024 / 1024:.1f} MB" if size >= 1024 * 1024 else f"{max(size // 1024, 1)} KB"


def _pdf_pages(content: bytes) -> tuple[list, int]:
    """Return pictures of the first pages, and the number of pages."""
    with PDF_LOCK:
        pdf = pdfium.PdfDocument(content)
        try:
            count = len(pdf)
            return [pdf[number].render(scale=1.5).to_pil().convert("RGB")
                    for number in range(min(count, PDF_PAGES_SHOWN))], count
        finally:
            pdf.close()


def _show_pdf(receipt_id: str, content: bytes) -> None:
    # Only the last PDF is remembered. Signing out forgets it
    if st.session_state.get("pdf_preview", ("",))[0] != receipt_id:
        try:
            pages, count = _pdf_pages(content)
        except Exception:  # A preview must never stop somebody from opening the claim
            pages, count = [], 0
        st.session_state.pdf_preview = (receipt_id, pages, count)
    _, pages, count = st.session_state.pdf_preview
    if not pages:
        st.caption("This PDF cannot be shown here. Please download it.")
    for page in pages:
        st.image(page)
    if count > len(pages) > 0:
        st.caption(f"The first {len(pages)} of {count} pages. Download the file to see them all.")


def show_file(database: Path, user: User, claim: Claim, receipt: Receipt) -> None:
    file = get_receipt_file(database, user, claim.id, receipt.id)
    if file is None:
        st.caption("This claim has no receipt file.")
        return
    media_type, content = file
    with st.container(key=f"preview-{receipt.id}"):
        if media_type == "application/pdf":
            _show_pdf(receipt.id, content)
            st.download_button("Download the receipt (PDF)", content, "receipt.pdf", media_type,
                               key=f"file-{receipt.id}", icon=":material/download:")
        else:
            st.image(content)
        about = [receipt.file_name or "", FILE_TYPES.get(media_type, media_type),
                 file_size(content)]
        st.caption(" · ".join(plain(text) for text in about if text))


def _show_value(value) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        return money(value)
    if isinstance(value, list):
        return ", ".join(value)
    return value.strftime("%d %b %Y") if hasattr(value, "strftime") else (
        str(getattr(value, "value", value)))


def show_extracted(receipt: Receipt) -> None:
    """Show every detail that was read from the receipt or typed by a person."""
    with st.container(key=f"extracted-{receipt.id}"):
        left, right = st.columns(2)
    shown = [(name, getattr(receipt, name)) for name in Receipt.model_fields
             if name not in HIDDEN_FIELDS]
    shown = [(name, value) for name, value in shown if value not in (None, "", [])]
    for position, (name, value) in enumerate(shown):
        (left if position % 2 == 0 else right).markdown(
            f":gray[{field_label(name)}]  \n**{plain(_show_value(value))}**")
    if receipt.line_items:
        st.markdown("**Line items**")
        st.dataframe(pd.DataFrame({
            "Description": [item.description or "Unreadable" for item in receipt.line_items],
            "Amount": [money(item.amount) if item.amount is not None else "Unreadable"
                       for item in receipt.line_items],
            "Kind": [item.kind.value if item.kind else "Not set" for item in receipt.line_items],
        }), hide_index=True, width="stretch")


def show_event(name: str, event: ClaimEvent, about: str = "") -> None:
    """One thing that happened. about says which claim it was."""
    time = event.created_at.astimezone().strftime("%d %b %Y, %H:%M")
    with st.container(key=f"event-{name}", gap="xsmall"):
        st.markdown(f"**{plain(event.action)}** · {plain(event.by)}")
        first = f"{plain(about)} · {time}" if about else time
        st.caption(f"{first}  \n{plain(event.comment)}" if event.comment else first)


def show_history(database: Path, user: User, claim: Claim) -> None:
    with card("history"):
        st.subheader("History")
        for number, event in enumerate(reversed(list_events(database, user, claim.id))):
            show_event(f"history-{number}", event)


# ---------- Finding claims in a list ----------

def filter_claims(name: str, records: list[ClaimRecord], choices: dict, search_text,
                  label: str, placeholder: str, first: str) -> list[ClaimRecord]:
    """Show a search box and filters. Returns the claims that match all of them.

    choices maps each filter to a check of one record. search_text(record) returns
    the words that the search box looks in.
    """
    with card(f"filters-{name}"):
        left, middle, right = split(f"filters-{name}", [3, 2, 2])
        search = left.text_input(label, placeholder=placeholder, icon=":material/search:",
                                 key=f"{name}-search").strip().lower()
        choice = middle.selectbox("Show", list(choices), index=list(choices).index(first),
                                  key=f"{name}-show")
        days = right.date_input("Submitted between", value=(), format="DD/MM/YYYY",
                                key=f"{name}-days", help="Choose the first and the last day.")
    start, end = (*days, None, None)[:2]  # Only the first day is known while choosing
    shown = [record for record in records
             if choices[choice](record) and search in search_text(record).lower()
             and (start is None or _first_submitted(record.claim) >= start)
             and (end is None or _first_submitted(record.claim) <= end)]
    st.caption(f"{len(shown)} of {len(records)} claims")
    return shown


def first_rows(name: str, records: list[ClaimRecord]) -> list[ClaimRecord]:
    """Long lists are shown a part at a time, so the page stays fast."""
    return records[:st.session_state.get(f"rows-{name}", ROWS_AT_ONCE)]


def show_more_button(name: str, records: list[ClaimRecord]) -> None:
    shown = st.session_state.get(f"rows-{name}", ROWS_AT_ONCE)
    if len(records) > shown:
        st.button(f"Show more ({len(records) - shown} left)", icon=":material/expand_more:",
                  on_click=st.session_state.update, kwargs={f"rows-{name}": shown + ROWS_AT_ONCE})


# ---------- Changing a receipt ----------

def remove_and_refresh(database: Path, user: User, record: ClaimRecord, receipt: Receipt) -> None:
    try:
        updated = remove_receipt(database, user, record.claim.id, record.version, receipt.id)
    except AccessError as error:
        st.error(str(error))
        return
    if updated:
        open_claim(updated)
    else:
        close_claim()
    set_message("The receipt was removed.")
    st.rerun()


def show_correction(database: Path, user: User, record: ClaimRecord, receipt: Receipt) -> None:
    trail(plain(claim_number(record.claim)), "Check the details", back="Back to the claim",
          on_click=open_claim, args=(record,))
    page_header("Check the details", "The receipt is saved. Correct anything that is wrong.")
    if user.role == Role.EMPLOYEE:
        show_steps(STEPS, now=3)
    if record.claim.status == ClaimStatus.INFO_REQUESTED:
        show_comment(record.claim)
    file_side, details_side = split("correction", [2, 3])
    with file_side, card("file"):
        st.subheader("Receipt")
        show_file(database, user, record.claim, receipt)
    with details_side, card("details"):
        not_confirmed = confirm_unreadable(receipt)
        values = show_inputs(receipt)
        values["unreadable_fields"] = not_confirmed
        if not st.button("Save and check policy", type="primary", width="stretch"):
            return
        try:
            updated = correct_receipt(database, user, record.claim.id, record.version,
                                      apply_values(receipt, values))
        except ValidationError as error:
            fields = ", ".join(field_label(str(e["loc"][0])) for e in error.errors())
            st.error(f"Please check: {fields}")
        except AccessError as error:
            st.error(str(error))
        else:
            open_claim(updated)
            reminder = (" Send the claim back when you are ready."
                        if updated.claim.status == ClaimStatus.INFO_REQUESTED else "")
            set_message("Saved and checked against the policy." + reminder)
            st.rerun()
