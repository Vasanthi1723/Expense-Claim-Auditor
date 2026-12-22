"""Finds bills claimed more than once (policy rule P10). Owner: Member 2."""

from difflib import SequenceMatcher

from core.models import Receipt
from core.text_tools import split_words

# Words that carry no information when comparing vendor names
COMPANY_WORDS = {"pvt", "private", "ltd", "limited", "llp", "the"}
# Text sometimes entered when a bill has no number
EMPTY_BILL_NUMBERS = {"", "na", "nil", "none", "null"}
# How alike two vendor names must be (1.0 is identical). Allows small misreadings.
VENDOR_SIMILARITY = 0.85


def _clean_bill_number(receipt: Receipt) -> str:
    """Make "GB-1290", "gb 1290" and "GB1290" equal."""
    text = "".join(split_words(receipt.bill_number)).lstrip("0")
    return "" if text in EMPTY_BILL_NUMBERS else text


def _same_vendor(a: Receipt, b: Receipt, allow_misreading: bool) -> bool:
    name_a = " ".join(w for w in split_words(a.vendor) if w not in COMPANY_WORDS)
    name_b = " ".join(w for w in split_words(b.vendor) if w not in COMPANY_WORDS)
    if not name_a or not name_b:
        return False
    if not allow_misreading:
        return name_a == name_b
    return SequenceMatcher(None, name_a, name_b).ratio() >= VENDOR_SIMILARITY


def _same_date_and_amount(a: Receipt, b: Receipt) -> bool:
    if None in (a.expense_date, b.expense_date, a.total_amount, b.total_amount):
        return False
    return a.expense_date == b.expense_date and abs(a.total_amount - b.total_amount) < 0.01


def is_same_bill(a: Receipt, b: Receipt) -> bool:
    number_a, number_b = _clean_bill_number(a), _clean_bill_number(b)
    same_number = number_a != "" and number_a == number_b
    different_numbers = number_a != "" and number_b != "" and number_a != number_b

    # "Hotel A" and "Hotel B" look alike. If their bill numbers also differ,
    # the names must match exactly.
    same_vendor = _same_vendor(a, b, allow_misreading=not different_numbers)
    same_details = _same_date_and_amount(a, b)

    # Two shops can both issue bill number 215, so a matching number also
    # needs the same vendor, or the same date and amount.
    if same_number:
        return same_vendor or same_details
    return same_vendor and same_details


def find_duplicates(receipts: list[Receipt]) -> dict[str, str]:
    """Return {duplicate receipt id: original receipt id}.

    The receipt submitted first is the original. Every employee's receipts are
    compared, so two people cannot claim the same bill.
    """
    originals: list[Receipt] = []
    duplicates: dict[str, str] = {}
    for receipt in sorted(receipts, key=lambda r: r.submitted_on):
        match = next((o for o in originals if is_same_bill(receipt, o)), None)
        if match:
            duplicates[receipt.id] = match.id
        else:
            originals.append(receipt)
    return duplicates
