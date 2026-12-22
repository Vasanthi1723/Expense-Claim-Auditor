"""Creates the month-end report. Owner: Member 3."""

import csv
import io

from core.models import AuditResult, Claim, ClaimStatus, Receipt

COLUMNS = [
    "Employee name", "Vendor", "Bill number", "Date", "Category",
    "Claimed amount", "Allowed amount", "Audit outcome", "Rule ID", "Reason",
    "Claim Status", "Finance Note",
]


def _safe_text(text: str | None) -> str:
    """Stop Excel from running text on a receipt, such as "=1+1", as a formula."""
    text = text or ""
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


def _amount(value: float | None) -> str:
    """Blank means unknown or not decided. It does not mean zero."""
    return "" if value is None else f"{value:.2f}"


def _make_row(claim: Claim, receipt: Receipt, result: AuditResult | None) -> list[str]:
    claimed = result.claimed_amount if result else receipt.total_amount
    status = ClaimStatus(claim.status).value if claim.status else ""
    return [
        _safe_text(claim.employee_name),
        _safe_text(receipt.vendor),
        _safe_text(receipt.bill_number),
        receipt.expense_date.isoformat() if receipt.expense_date else "",
        receipt.category.value if receipt.category else "",
        _amount(claimed),
        _amount(result.allowed_amount) if result else "",
        result.outcome.value if result else "",
        _safe_text(result.policy_ref) if result else "",
        _safe_text(result.reason) if result else "Not checked against the policy yet",
        # These two describe the whole claim, so they repeat on each of its rows
        status,
        _safe_text(claim.finance_note),
    ]


def create_csv(claims: list[Claim]) -> bytes:
    """Return the report as CSV data, ready to download.

    There is one row for each audited line. A receipt that has not been audited
    still gets a row, so nothing is left out of the report by accident.
    """
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(COLUMNS)
    for claim in claims:
        for receipt in claim.receipts:
            results = [r for r in claim.results if r.receipt_id == receipt.id]
            for result in results or [None]:
                writer.writerow(_make_row(claim, receipt, result))
    # "utf-8-sig" tells Excel to show Hindi, Telugu and ₹ correctly
    return output.getvalue().encode("utf-8-sig")
