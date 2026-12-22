"""Shared data structures used by every part of the app.

Change this file with care, because every other file depends on it.

A value of None means "missing or unreadable". Never replace it with a guess.
All amounts are in rupees.
"""

from datetime import date
from enum import Enum

from pydantic import BaseModel, Field


# ---------- Fixed choices ----------

class Category(str, Enum):
    HOTEL = "Hotel"
    MEAL = "Meal"
    CLIENT_MEAL = "Client meal"
    LOCAL_TRAVEL = "Local travel"
    INTERCITY_TRAVEL = "Intercity travel"
    LAUNDRY = "Laundry"
    OTHER = "Other"


class ItemKind(str, Enum):
    """What one line of a bill is for. The AI suggests it and Python uses it."""

    FOOD = "Food"
    ACCOMMODATION = "Accommodation"
    TRAVEL = "Travel"
    LAUNDRY = "Laundry"
    SERVICE_CHARGE = "Service charge"  # Also tips, packing and discounts
    ALCOHOL = "Alcohol"
    TOBACCO = "Tobacco"
    ENTERTAINMENT = "Entertainment"
    PERSONAL_CARE = "Personal care"
    FINE = "Fine or penalty"
    OTHER = "Other"  # Something else, or not clear. A person must check it


class Outcome(str, Enum):
    """The result our Python rules give to each line."""

    WITHIN_POLICY = "Within policy"
    OVER_LIMIT = "Over limit"
    NEEDS_INFO = "Needs info"
    POSSIBLE_DUPLICATE = "Possible duplicate"
    NOT_REIMBURSABLE = "Not reimbursable"


class ClaimStatus(str, Enum):
    """The final decision made by a person in finance."""

    NEEDS_REVIEW = "Needs Review"
    INFO_REQUESTED = "Info Requested"  # Waiting for the employee
    APPROVED = "Approved"
    REJECTED = "Rejected"


# ---------- Receipts ----------

class LineItem(BaseModel):
    """One line printed on a bill. The amount excludes GST."""

    description: str
    amount: float | None = None
    kind: ItemKind | None = None  # None in claims saved before kinds were added


class Receipt(BaseModel):
    """One bill, as read by Gemini and corrected by the user."""

    # Added by the app
    id: str
    employee_name: str
    submitted_on: date
    employee_note: str = ""
    file_name: str | None = None
    has_receipt: bool = True  # False for small claims made without a bill

    # Main details
    vendor: str | None = None
    bill_number: str | None = None
    expense_date: date | None = None
    category: Category | None = None
    city: str | None = None
    line_items: list[LineItem] = Field(default_factory=list)

    # Amounts
    amount_before_gst: float | None = None
    gst_amount: float | None = None
    total_amount: float | None = None
    amount_in_words: str | None = None

    # Hotel details
    check_in_date: date | None = None
    nights: int | None = None
    guest_name: str | None = None
    company_gstin: str | None = None
    breakfast_included: bool | None = None

    # Details needed by other policy rules
    meal_type: str | None = None  # Breakfast, Lunch, Dinner or Snack
    travel_class: str | None = None  # For example Economy or 2nd AC
    trip_nights: int | None = None  # Used by the laundry rule
    attendees: list[str] = Field(default_factory=list)
    business_purpose: str | None = None
    approval_reference: str | None = None

    # Names of fields that Gemini could not read clearly
    unreadable_fields: list[str] = Field(default_factory=list)


class OwnedReceipt(Receipt):
    """A receipt and the account it belongs to. Only used while checking the rules.

    This is separate from Receipt because the AI is asked for Receipt's fields.
    """

    owner_id: int


# ---------- Audit results and claims ----------

class AuditResult(BaseModel):
    """The outcome for one line of a receipt."""

    receipt_id: str
    line_index: int | None = None  # 0 is the first line; None is the whole bill
    outcome: Outcome
    reason: str
    policy_ref: str = ""  # For example "P4"
    claimed_amount: float | None = None
    allowed_amount: float | None = None


class Claim(BaseModel):
    """All receipts from one employee for one month."""

    id: str
    employee_name: str
    month: str  # For example "2026-12"
    receipts: list[Receipt] = Field(default_factory=list)
    results: list[AuditResult] = Field(default_factory=list)
    status: ClaimStatus = ClaimStatus.NEEDS_REVIEW
    finance_note: str = ""


# ---------- Policy ----------

class TierLimits(BaseModel):
    """A limit that depends on the city."""

    tier_1: float
    tier_2: float
    tier_3: float


class CustomRule(BaseModel):
    """A simple rule added in the app, for example:
    if Local travel total_amount > 1000, then Needs info.
    """

    name: str
    category: Category | None = None  # None means every category
    field: str  # The name of a Receipt field
    operator: str  # One of: >, <, =, is missing
    value: str | float | None = None
    outcome: Outcome
    reason: str
    enabled: bool = True


class Policy(BaseModel):
    """Every limit the rules need. Default values are in default_policy.json."""

    company_name: str
    company_gstin: str
    tier_1_cities: list[str]
    tier_2_cities: list[str]  # Any city not listed is Tier 3

    claim_window_days: int
    receipt_required_above: float
    no_receipt_monthly_cap: float
    hotel_per_night: TierLimits
    meals_per_day: TierLimits
    client_meal_per_head: float
    local_travel_per_day: float
    allowed_flight_classes: list[str]
    allowed_train_classes: list[str]
    flight_approval_above: float
    laundry_trip_longer_than_nights: int
    laundry_per_day: float
    not_reimbursable_keywords: list[str]
    not_reimbursable_kinds: list[ItemKind] = Field(default_factory=lambda: [
        ItemKind.ALCOHOL, ItemKind.TOBACCO, ItemKind.ENTERTAINMENT,
        ItemKind.PERSONAL_CARE, ItemKind.FINE])  # A default, so older saved policies still load
    finance_head_approval_above: float

    custom_rules: list[CustomRule] = Field(default_factory=list)
