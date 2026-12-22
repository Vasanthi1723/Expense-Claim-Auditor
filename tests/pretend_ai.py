"""A stand-in for Gemini and Groq, so trying the app uses no quota."""

from uuid import uuid4

from core.models import Category, ItemKind, LineItem, Receipt


def pretend_to_read(file, employee_name, note, submitted_on):
    """A made-up taxi bill, with one detail the AI "could not read"."""
    number = uuid4().hex[:6].upper()
    return Receipt(
        id=uuid4().hex, employee_name=employee_name, submitted_on=submitted_on,
        employee_note=note, file_name=file.name, vendor=f"Test Cabs {number}", bill_number=number,
        expense_date=submitted_on, category=Category.LOCAL_TRAVEL, city="Hyderabad",
        line_items=[LineItem(description="Taxi fare", amount=640, kind=ItemKind.TRAVEL)],
        amount_before_gst=640, gst_amount=0, total_amount=640, unreadable_fields=["line_items"])
