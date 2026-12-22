"""Tests for the CSV report."""

import csv
import io

import pytest

from core.database import load_default_policy, load_fake_receipts
from core.models import AuditResult, Claim, ClaimStatus, Outcome
from core.reports import COLUMNS, create_csv
from core.rules import check_claims


def make_claim(**receipt_changes):
    receipt = load_fake_receipts()[3].model_copy(update=receipt_changes)  # R04, dinner
    return Claim(id="C1", employee_name="Asha Rao", month="2026-12", receipts=[receipt])


def read_rows(claims):
    text = create_csv(claims).decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text, newline="")))


def test_no_claims_gives_only_the_headings():
    assert create_csv([]).decode("utf-8-sig") == ",".join(COLUMNS) + "\r\n"


def test_all_columns_are_filled_in():
    claim = make_claim()
    claim.results = [AuditResult(
        receipt_id="R04", line_index=0, outcome=Outcome.OVER_LIMIT, reason="Over the cap, by ₹160",
        policy_ref="P4", claimed_amount=640, allowed_amount=480)]
    assert read_rows([claim]) == [{
        "Employee name": "Asha Rao", "Vendor": "Green Bowl Kitchen", "Bill number": "GB-1290",
        "Date": "2026-12-09", "Category": "Meal", "Claimed amount": "640.00",
        "Allowed amount": "480.00", "Audit outcome": "Over limit", "Rule ID": "P4",
        "Reason": "Over the cap, by ₹160",
        "Claim Status": "Needs Review", "Finance Note": "",
    }]


def test_every_audited_line_of_the_fake_receipts_has_a_row():
    receipts = load_fake_receipts()
    results = check_claims(receipts, load_default_policy())
    claim = Claim(id="C1", employee_name="Test", month="2026-12",
                  receipts=receipts, results=results)
    rows = read_rows([claim])
    assert [row["Audit outcome"] for row in rows] == [r.outcome.value for r in results]
    assert len(rows) == 13  # R06 has two lines
    assert "శ్రీ సాయి ట్రావెల్స్" in [row["Vendor"] for row in rows]


def test_missing_values_are_blank_not_zero():
    claim = make_claim(vendor=None, bill_number=None, expense_date=None, category=None,
                       total_amount=None)
    claim.results = check_claims(claim.receipts, load_default_policy())
    row = read_rows([claim])[0]
    for column in ("Vendor", "Bill number", "Date", "Category", "Claimed amount", "Allowed amount"):
        assert row[column] == ""
    assert row["Audit outcome"] == "Needs info"


def test_receipt_without_results_is_not_left_out():
    row = read_rows([make_claim()])[0]
    assert (row["Claimed amount"], row["Audit outcome"]) == ("640.00", "")
    assert row["Reason"] == "Not checked against the policy yet"


def test_text_cannot_run_as_an_excel_formula():
    row = read_rows([make_claim(vendor='=HYPERLINK("http://bad")', bill_number=" +123")])[0]
    assert row["Vendor"].startswith("'=")
    assert row["Bill number"].startswith("' +")


def test_excel_is_told_the_text_is_utf8():
    assert create_csv([]).startswith(b"\xef\xbb\xbf")


# ---------- Claim Status and Finance Note ----------

def test_new_columns_come_after_the_original_ten():
    assert COLUMNS == [
        "Employee name", "Vendor", "Bill number", "Date", "Category",
        "Claimed amount", "Allowed amount", "Audit outcome", "Rule ID", "Reason",
        "Claim Status", "Finance Note",
    ]


@pytest.mark.parametrize("note", ["Checked by Anita", ""])
@pytest.mark.parametrize("status, text", [
    (ClaimStatus.APPROVED, "Approved"),
    (ClaimStatus.REJECTED, "Rejected"),
    (ClaimStatus.NEEDS_REVIEW, "Needs Review"),
])
def test_status_and_note(status, text, note):
    claim = make_claim()
    claim.status, claim.finance_note = status, note
    row = read_rows([claim])[0]
    assert (row["Claim Status"], row["Finance Note"]) == (text, note)


def test_status_and_note_repeat_only_for_their_own_claim():
    hotel = load_fake_receipts()[5]  # R06 has two lines
    rejected = Claim(id="C1", employee_name="Vikram Singh", month="2026-12", receipts=[hotel],
                     results=check_claims([hotel], load_default_policy()),
                     status=ClaimStatus.REJECTED, finance_note="Remove the beer")
    approved = make_claim()
    approved.status = ClaimStatus.APPROVED
    rows = read_rows([rejected, approved])
    assert [(row["Claim Status"], row["Finance Note"]) for row in rows] == [
        ("Rejected", "Remove the beer"), ("Rejected", "Remove the beer"), ("Approved", "")]


def test_missing_status_and_note_are_blank():
    claim = make_claim()
    claim.status = claim.finance_note = None
    row = read_rows([claim])[0]
    assert (row["Claim Status"], row["Finance Note"]) == ("", "")


@pytest.mark.parametrize("note", [
    "बिल दोबारा भेजें", "దయచేసి బిల్లు మళ్లీ పంపండి", 'First line\nSecond, "quoted" line',
])
def test_note_text_is_kept_exactly(note):
    claim = make_claim()
    claim.finance_note = note
    assert read_rows([claim])[0]["Finance Note"] == note


def test_note_cannot_run_as_an_excel_formula():
    claim = make_claim()
    claim.finance_note = "=1+1"
    assert read_rows([claim])[0]["Finance Note"] == "'=1+1"
