"""Checks receipts against the policy. No AI is used here.

How check_claims() works, for each receipt:
  1. Is the bill a duplicate?                   -> Possible duplicate
  2. Is the line something we never pay for?    -> Not reimbursable
  3. Is anything missing or contradictory?      -> Needs info
  4. Is the line above a limit or daily cap?    -> Over limit
  5. Otherwise                                  -> Within policy
Rules added in the app (custom rules) are then applied. They can make a result
stricter, but never more generous.

Every limit comes from the Policy object, never from this file.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum

from core.duplicates import find_duplicates
from core.models import (
    AuditResult, Category, Claim, ClaimStatus, CustomRule, ItemKind, Outcome, OwnedReceipt,
    Policy, Receipt, TierLimits,
)
from core.text_tools import contains_phrase, rupees_from_words, split_words

ROUNDING = 1.0  # Bills are often rounded to the nearest rupee
SMALL = 0.005  # Ignore differences smaller than one paisa

# ---------- Words that need context ----------

# Some forbidden words are harmless in these phrases.
SAFE_PHRASES = [
    "non alcoholic", "non alcohol", "alcohol free", "zero alcohol",
    "alcohol wipe", "alcohol swab", "alcohol sanitiser", "alcohol sanitizer",
    "ginger beer", "root beer", "beer batter", "beer battered",
    "wine vinegar", "wine sauce", "rum cake", "rum ball", "rum raisin",
    "kingfisher water", "kingfisher mineral water", "kingfisher drinking water",
    "kingfisher packaged drinking water", "kingfisher soda", "kingfisher club soda",
    "fine dining", "fine dine", "fine food",
    "personal pizza", "personal pan",
]
NON_ALCOHOLIC = ("non alcoholic", "non alcohol", "alcohol free", "zero alcohol")

# Names that show what an item is, even if the AI gets its kind wrong. This is
# only word knowledge. The policy decides which kinds are not paid.
KNOWN_ITEMS = {
    ItemKind.ALCOHOL: [
        "kingfisher", "old monk", "breezer", "budweiser", "heineken", "carlsberg", "tuborg",
        "bira 91", "bacardi", "smirnoff", "absolut vodka", "johnnie walker", "jack daniel",
        "chivas", "royal stag", "royal challenge", "blenders pride", "imperial blue",
        "magic moments", "mcdowell", "rum", "tequila", "brandy",
    ],
    ItemKind.TOBACCO: ["marlboro", "gold flake", "navy cut", "cigar", "beedi", "gutka", "hookah"],
    ItemKind.FINE: ["traffic challan", "police challan", "e challan"],
    ItemKind.ENTERTAINMENT: [
        "movie on demand", "movies on demand", "video on demand", "pay per view",
        "in room movie", "pay tv",
    ],
    ItemKind.PERSONAL_CARE: ["toiletry", "shampoo", "toothpaste", "deodorant", "shaving kit"],
}

# "Fine" and "personal" have several meanings. They are only rejected when one
# of these words is on the same line. Otherwise the app asks.
CONTEXT_NEEDED = {
    "fine": ["traffic", "parking", "late", "speeding", "overspeeding", "police",
             "challan", "penalty", "violation", "charge", "fee", "payment"],
    "personal": ["purchase", "shopping", "item", "care", "use", "expense", "gift"],
}

# These bills can include alcohol or a minibar, so their lines must be checked
CATEGORIES_NEEDING_LINES = {Category.HOTEL, Category.MEAL, Category.CLIENT_MEAL}

# Used to sort the lines of a hotel bill
ROOM_WORDS = ["room", "tariff", "accommodation", "lodging", "stay"]
FOOD_WORDS = ["room service", "restaurant", "breakfast", "lunch", "dinner", "meal",
              "food", "snack", "tea", "coffee"]
LAUNDRY_WORDS = ["laundry", "ironing", "dry cleaning"]

# Different ways of writing the same travel class
CLASS_NAMES = {
    "1a": "1st ac", "1ac": "1st ac", "first ac": "1st ac", "ac first class": "1st ac",
    "2a": "2nd ac", "2ac": "2nd ac", "second ac": "2nd ac", "ac 2 tier": "2nd ac",
    "3a": "3rd ac", "3ac": "3rd ac", "third ac": "3rd ac", "ac 3 tier": "3rd ac",
    "sl": "sleeper", "cc": "chair car", "2s": "second sitting",
}
PREMIUM_CLASSES = {"business", "first", "premium economy", "1st ac", "executive chair car"}


@dataclass
class Line:
    """One line of a receipt, with its share of GST worked out."""

    index: int | None
    words: list[str]
    category: Category | None
    before_gst: float | None
    claimed: float | None  # Includes this line's share of GST
    description: str = ""
    kind: ItemKind | None = None


# ---------- Formatting ----------

def _money(amount: float) -> str:
    return f"₹{amount:,.2f}".removesuffix(".00")


def _day(value: date) -> str:
    return value.strftime("%d %b %Y")


# ---------- Reading a receipt ----------

def _amount_before_gst(receipt: Receipt) -> float | None:
    if receipt.amount_before_gst is not None:
        return receipt.amount_before_gst
    if receipt.total_amount is not None and receipt.gst_amount is not None:
        return receipt.total_amount - receipt.gst_amount
    return None


def _line_category(receipt: Receipt, words: list[str]) -> Category | None:
    """Hotel bills can also contain food and laundry, which have their own limits."""
    if receipt.category != Category.HOTEL:
        return receipt.category

    def has(options):
        return any(contains_phrase(words, option) for option in options)

    if has(LAUNDRY_WORDS):
        return Category.LAUNDRY
    if has(FOOD_WORDS) and (contains_phrase(words, "room service") or not has(ROOM_WORDS)):
        return Category.MEAL
    return Category.HOTEL


def _split_into_lines(receipt: Receipt) -> list[Line]:
    """Share the total between the lines, so the lines add up to the bill.

    GST and discounts are shared in proportion to each line's amount.
    """
    total, before_gst = receipt.total_amount, _amount_before_gst(receipt)
    if not receipt.line_items:
        return [Line(None, [], receipt.category, before_gst, total)]

    amounts = [item.amount for item in receipt.line_items]
    if len(amounts) == 1 and amounts[0] is None:
        amounts = [total]
    positive_sum = sum(a for a in amounts if a and a > 0)
    can_split = None not in amounts and positive_sum > 0

    lines = []
    for index, item in enumerate(receipt.line_items):
        words = split_words(item.description)
        share = max(amounts[index], 0) / positive_sum if can_split else None
        lines.append(Line(
            index, words, _line_category(receipt, words),
            before_gst * share if share is not None and before_gst is not None else None,
            round(total * share, 2) if share is not None and total is not None else None,
            item.description, item.kind,
        ))

    # Give any leftover paisa to the largest line
    if can_split and total is not None:
        largest = max(lines, key=lambda line: line.claimed)
        largest.claimed = round(largest.claimed + total - sum(x.claimed for x in lines), 2)
    return lines


# ---------- Step 2: things we never pay for ----------

def _without_safe_phrases(words: list[str]) -> list[str]:
    """Remove harmless phrases, so "ginger beer and whisky" leaves "and whisky"."""
    remaining = " ".join(words)
    for phrase in SAFE_PHRASES:
        if contains_phrase(words, phrase):
            # A non-alcoholic beer is safe, so the words after it are safe too
            if phrase in NON_ALCOHOLIC:
                remaining = remaining.replace("beer", "").replace("wine", "")
            remaining = remaining.replace(phrase, "")
    return remaining.split()


def _forbidden_word(words: list[str], policy: Policy) -> tuple[str, bool] | None:
    """Return (word, is_certain) if the line has a forbidden word."""
    remaining_words = _without_safe_phrases(words)
    unsure = None
    for keyword in policy.not_reimbursable_keywords:
        if not contains_phrase(remaining_words, keyword):
            continue
        context = CONTEXT_NEEDED.get(keyword.casefold())
        only_word = len(remaining_words) == 1
        if not context or only_word or any(contains_phrase(remaining_words, c) for c in context):
            return keyword, True
        unsure = keyword
    return (unsure, False) if unsure else None


def _known_kind(words: list[str]) -> ItemKind | None:
    """Recognise well-known names, such as Old Monk or Marlboro."""
    remaining = _without_safe_phrases(words)
    for kind, names in KNOWN_ITEMS.items():
        if any(contains_phrase(remaining, name) for name in names):
            return kind
    return None


def _check_item(line: Line, policy: Policy) -> tuple[Outcome, str] | None:
    """P9: decide if the item can be paid. Returns None if there is no problem.

    The AI only suggests a kind. This function makes the decision, using the
    policy's words first, then known names, then the AI's suggestion.
    """
    if line.index is None:
        return None  # The bill has no separate lines
    has_safe_phrase = any(contains_phrase(line.words, phrase) for phrase in SAFE_PHRASES)
    is_non_alcoholic = any(contains_phrase(line.words, phrase) for phrase in NON_ALCOHOLIC)

    word = _forbidden_word(line.words, policy)
    if word and word[1]:
        return Outcome.NOT_REIMBURSABLE, f'The policy does not pay for "{word[0]}"'

    known = _known_kind(line.words)
    if known in policy.not_reimbursable_kinds:
        if known == ItemKind.ALCOHOL and is_non_alcoholic:
            return Outcome.NEEDS_INFO, f'Check if "{line.description}" contains alcohol'
        return Outcome.NOT_REIMBURSABLE, (
            f'"{line.description}" is {known.value.lower()}, which the policy does not pay for')

    if line.kind in policy.not_reimbursable_kinds:
        if has_safe_phrase:  # The AI and the words disagree, so ask a person
            return Outcome.NEEDS_INFO, (
                f'"{line.description}" was read as {line.kind.value.lower()}, but may be harmless. '
                "Check its kind")
        return Outcome.NOT_REIMBURSABLE, (
            f'"{line.description}" was read as {line.kind.value.lower()}, '
            "which the policy does not pay for")

    if word:
        return Outcome.NEEDS_INFO, f'Check what "{word[0]}" means on this line'
    if line.kind == ItemKind.OTHER:
        return Outcome.NEEDS_INFO, (
            f'It is not clear what "{line.description}" is. Choose its kind')
    return None


def _breakfast_already_paid(receipt: Receipt, line: Line, receipts: list[Receipt]) -> bool:
    """P4: was breakfast on this day already part of a hotel stay?"""
    is_breakfast = contains_phrase(split_words(receipt.meal_type), "breakfast") or (
        contains_phrase(line.words, "breakfast"))
    if line.category != Category.MEAL or not is_breakfast or receipt.expense_date is None:
        return False
    for hotel in receipts:
        if (
            hotel.id != receipt.id
            and hotel.category == Category.HOTEL
            and hotel.breakfast_included
            and _employee(hotel) == _employee(receipt)
            and hotel.check_in_date and hotel.nights
        ):
            first_morning = hotel.check_in_date + timedelta(days=1)
            last_morning = hotel.check_in_date + timedelta(days=hotel.nights)
            if first_morning <= receipt.expense_date <= last_morning:
                return True
    return False


# ---------- Step 3: missing or contradictory details ----------

def _employee(receipt: Receipt) -> str:
    """Accounts keep two people with the same name apart. Older claims only have a name."""
    if isinstance(receipt, OwnedReceipt):
        return f"#{receipt.owner_id}"  # split_words removes "#", so no name can equal this
    return " ".join(split_words(receipt.employee_name))


def _amount_problems(receipt: Receipt) -> list[tuple[str, str]]:
    total = receipt.total_amount
    if total is None:
        return [("", "The total amount is missing or unreadable")]
    if total <= 0:
        return [("", "The total amount must be more than zero")]

    problems = []
    before_gst, gst = _amount_before_gst(receipt), receipt.gst_amount
    if before_gst is not None and gst is not None and abs(before_gst + gst - total) > ROUNDING:
        problems.append(("", f"{_money(before_gst)} plus GST of {_money(gst)} does not equal "
                             f"the total of {_money(total)}"))

    amounts = [item.amount for item in receipt.line_items]
    if amounts and None not in amounts:
        # Lines may be printed with or without GST
        allowed_sums = [x for x in (before_gst, total) if x is not None]
        if all(abs(sum(amounts) - x) > ROUNDING for x in allowed_sums):
            problems.append(("", f"The lines add up to {_money(sum(amounts))}, which does not "
                                 f"match the bill total of {_money(total)}"))

    if receipt.amount_in_words and receipt.amount_in_words.strip():
        in_words = rupees_from_words(receipt.amount_in_words)
        if in_words is None:
            problems.append(("", "The amount in words could not be checked against the figures"))
        elif abs(in_words - total) >= ROUNDING:
            problems.append(("", f"The amount in words is {_money(in_words)}, but the figures "
                                 f"say {_money(total)}"))
    return problems


def _line_item_problems(receipt: Receipt) -> list[tuple[str, str]]:
    """If a line cannot be read, it could be alcohol or another forbidden item."""
    problems = []
    for number, item in enumerate(receipt.line_items, start=1):
        words = split_words(item.description)
        if not words or "unreadable" in words:
            problems.append(("P9", f"The description of line {number} is unreadable, so it "
                                   "could be something the policy does not pay for"))
        elif item.amount is None:
            problems.append(("", f"The amount of line {number} ({item.description}) "
                                 "is missing or unreadable"))
    if problems:
        return problems

    if "line_items" in receipt.unreadable_fields:
        return [("P9", "Some line items could not be read clearly, so items the policy "
                       "does not pay for cannot be ruled out")]
    if (not receipt.line_items and receipt.has_receipt
            and receipt.category in CATEGORIES_NEEDING_LINES):
        return [("P9", "The bill has no line items, so items the policy does not pay for "
                       "cannot be ruled out")]
    return []


def _general_problems(receipt: Receipt, policy: Policy) -> list[tuple[str, str]]:
    """Checks for every receipt. Returns (policy reference, message) pairs."""
    problems = _amount_problems(receipt) + _line_item_problems(receipt)

    if receipt.expense_date is None:
        problems.append(("", "The expense date is missing or unreadable"))
    else:
        age = (receipt.submitted_on - receipt.expense_date).days
        if age < 0:
            problems.append(("", "The expense date is after the date the claim was submitted"))
        elif age > policy.claim_window_days and not receipt.approval_reference:
            problems.append(("P1", f"Claimed {age} days after the expense. Claims after "
                                   f"{policy.claim_window_days} days need manager approval"))

    if receipt.has_receipt and not split_words(receipt.vendor):
        problems.append(("", "The vendor name is missing or unreadable"))
    if "bill_number" in receipt.unreadable_fields and not receipt.bill_number:
        problems.append(("", "The bill number is unreadable"))
    if not receipt.has_receipt and (receipt.total_amount or 0) > policy.receipt_required_above:
        problems.append(("P2", "A receipt is required for expenses above "
                               f"{_money(policy.receipt_required_above)}"))
    if not split_words(receipt.business_purpose):
        problems.append(("P11", "The trip, client or project is missing"))
    return problems


def _category_problems(receipt: Receipt, category: Category | None,
                       policy: Policy) -> list[tuple[str, str]]:
    """Checks for one kind of expense."""
    problems = []

    if category is None:
        return [("", "The expense category is missing")]
    if category == Category.OTHER:
        return [("", "The policy has no limit for this kind of expense, so finance must decide")]

    if category in (Category.HOTEL, Category.MEAL, Category.LOCAL_TRAVEL):
        ref = {Category.HOTEL: "P3", Category.MEAL: "P4", Category.LOCAL_TRAVEL: "P6"}[category]
        if not split_words(receipt.city):
            problems.append((ref, "The city is missing"))
        elif not receipt.city.isascii():
            problems.append((ref, "Write the city name in English so its limit can be found"))

    if category == Category.HOTEL:
        if _amount_before_gst(receipt) is None and receipt.total_amount is not None:
            problems.append(("P3", "The hotel amount before GST is missing"))
        if not receipt.nights or receipt.nights < 1:
            problems.append(("P3", "The number of nights is missing"))
        if receipt.breakfast_included and receipt.check_in_date is None:
            problems.append(("P3", "The check-in date is missing"))
        if not split_words(receipt.company_gstin):
            problems.append(("P3", "The company GSTIN is not on the invoice"))
        elif "".join(split_words(receipt.company_gstin)) != "".join(split_words(policy.company_gstin)):
            problems.append(("P3", "The GSTIN on the invoice is not the company's GSTIN"))
        if not split_words(receipt.guest_name):
            problems.append(("P3", "The employee's name is not on the invoice"))
        elif not set(split_words(receipt.employee_name)) <= set(split_words(receipt.guest_name)):
            problems.append(("P3", f"The guest name ({receipt.guest_name}) does not match "
                                   f"the employee ({receipt.employee_name})"))

    elif category == Category.CLIENT_MEAL and not receipt.attendees:
        problems.append(("P5", "The attendee names are missing"))

    elif category == Category.INTERCITY_TRAVEL:
        travel_class = _travel_class(receipt.travel_class)
        flight_classes = {_travel_class(c) for c in policy.allowed_flight_classes}
        train_classes = {_travel_class(c) for c in policy.allowed_train_classes}
        if not travel_class:
            problems.append(("P7", "The travel class is missing"))
        elif travel_class not in flight_classes | train_classes | PREMIUM_CLASSES:
            problems.append(("P7", f"The travel class ({receipt.travel_class}) is not recognised"))
        elif (
            travel_class in flight_classes
            and (receipt.total_amount or 0) > policy.flight_approval_above
            and not receipt.approval_reference
        ):
            problems.append(("P7", f"Flights above {_money(policy.flight_approval_above)} "
                                   "need a prior-approval reference"))

    elif category == Category.LAUNDRY and _trip_nights(receipt) is None:
        problems.append(("P8", "The length of the trip is missing"))
    return problems


def _travel_class(text: str | None) -> str:
    words = " ".join(split_words(text))
    words = CLASS_NAMES.get(words, words).removesuffix(" class")
    return CLASS_NAMES.get(words, words)


def _trip_nights(receipt: Receipt) -> int | None:
    return receipt.trip_nights if receipt.trip_nights is not None else receipt.nights


# ---------- Step 4: limits ----------

def _city_limit(city: str, limits: TierLimits, policy: Policy) -> tuple[float, str]:
    """Return the limit and the tier name. "Pune, Maharashtra" counts as Pune."""
    name = split_words(city.split(",")[0])
    if name in [split_words(c) for c in policy.tier_1_cities]:
        return limits.tier_1, "Tier 1"
    if name in [split_words(c) for c in policy.tier_2_cities]:
        return limits.tier_2, "Tier 2"
    return limits.tier_3, "Tier 3"


def _find_limit(receipt: Receipt, category: Category, policy: Policy):
    """Return (policy ref, limit, group, description), or None if there is no limit.

    Lines with the same group share one limit. That is how separate bills from
    the same day are added together.
    """
    who, day = _employee(receipt), receipt.expense_date

    if category == Category.HOTEL:
        nightly, tier = _city_limit(receipt.city, policy.hotel_per_night, policy)
        text = f"the {tier} hotel limit of {_money(nightly)} per night before GST"
        return "P3", nightly * receipt.nights, ("hotel", receipt.id), text

    if category == Category.MEAL:
        limit, tier = _city_limit(receipt.city, policy.meals_per_day, policy)
        return "P4", limit, ("meal", who, day), (
            f"the {tier} meal cap of {_money(limit)} for {_day(day)}")

    if category == Category.CLIENT_MEAL and not receipt.approval_reference:
        per_head, people = policy.client_meal_per_head, len(receipt.attendees)
        return "P5", per_head * people, ("client meal", receipt.id), (
            f"the client meal limit of {_money(per_head)} per head for {people} people")

    if category == Category.LOCAL_TRAVEL:
        limit, city = policy.local_travel_per_day, " ".join(split_words(receipt.city))
        return "P6", limit, ("local", who, day, city), (
            f"the local travel cap of {_money(limit)} for {_day(day)}")

    if category == Category.LAUNDRY:
        limit = policy.laundry_per_day
        return "P8", limit, ("laundry", who, day), (
            f"the laundry cap of {_money(limit)} for {_day(day)}")
    return None


def _check_limit(line: Line, receipt: Receipt, policy: Policy, used: dict) -> AuditResult:
    """Compare a line with its limit. `used` remembers what each group has spent."""
    found = _find_limit(receipt, line.category, policy)
    if found is None:
        ref = "P5" if line.category == Category.CLIENT_MEAL else "P7"
        return _result(receipt, line, Outcome.WITHIN_POLICY, "Meets the policy", ref, line.claimed)

    ref, limit, group, text = found
    amount = line.before_gst if line.category == Category.HOTEL else line.claimed
    already_used = used[group]
    used[group] += amount

    if used[group] <= limit + SMALL:
        return _result(receipt, line, Outcome.WITHIN_POLICY, f"Within {text}", ref, line.claimed)

    # Pay only what is left of the limit. For hotels, GST is reduced to match.
    left = max(limit - already_used, 0)
    allowed = round(line.claimed * left / amount, 2)
    reason = f"The total of {_money(used[group])} is over {text}. {_money(allowed)} of this line is allowed"
    return _result(receipt, line, Outcome.OVER_LIMIT, reason, ref, allowed)


def _check_no_receipt_cap(result: AuditResult, receipt: Receipt, policy: Policy, used: dict):
    """P2: small claims without a receipt share one monthly cap."""
    if receipt.has_receipt or result.outcome != Outcome.WITHIN_POLICY:
        return result
    group = ("no receipt", _employee(receipt), receipt.expense_date.strftime("%Y-%m"))
    left = max(policy.no_receipt_monthly_cap - used[group], 0)
    used[group] += result.claimed_amount
    cap = _money(policy.no_receipt_monthly_cap)
    if result.claimed_amount <= left + SMALL:
        changes = {"reason": f"Small claim without a receipt, within the monthly cap of {cap}"}
    else:
        changes = {
            "outcome": Outcome.OVER_LIMIT, "allowed_amount": round(left, 2),
            "reason": f"Claims without a receipt add up to {_money(used[group])} this month, "
                      f"over the cap of {cap}",
        }
    return result.model_copy(update={"policy_ref": "P2", **changes})


# ---------- Rules added in the app ----------

def _custom_rule_matches(rule: CustomRule, receipt: Receipt) -> bool:
    """Raises ValueError if the rule itself is not set up correctly."""
    if rule.field not in Receipt.model_fields:
        raise ValueError(f"there is no field called {rule.field}")
    if rule.category is not None and rule.category != receipt.category:
        return False

    actual = getattr(receipt, rule.field)
    if rule.operator == "is missing":
        return actual is None or actual == [] or (isinstance(actual, str) and not actual.strip())
    if rule.operator not in (">", "<", "="):
        raise ValueError(f"the operator {rule.operator} is not known")
    if rule.value is None or not str(rule.value).strip():
        raise ValueError("it has no value to compare with")
    if actual is None:
        return False  # Nothing to compare. Use "is missing" to catch this.

    if isinstance(actual, Enum):
        actual = actual.value
    if isinstance(actual, list):
        actual = len(actual)  # For example: attendees > 5
    if isinstance(actual, bool):
        actual = "yes" if actual else "no"
    if isinstance(actual, date):
        expected = date.fromisoformat(str(rule.value))
    elif isinstance(actual, (int, float)):
        expected = float(str(rule.value).replace(",", ""))
    else:
        if rule.operator != "=":
            raise ValueError(f"{rule.field} is text, so only = can be used")
        actual, expected = split_words(actual), split_words(str(rule.value))

    if rule.operator == ">":
        return actual > expected
    if rule.operator == "<":
        return actual < expected
    return actual == expected


def _find_custom_rule(receipt: Receipt, policy: Policy, rejecting: bool):
    """Return (outcome, reason) for the first matching custom rule, or None."""
    for rule in policy.custom_rules:
        if not rule.enabled or rule.outcome == Outcome.WITHIN_POLICY:
            continue
        try:
            matches = _custom_rule_matches(rule, receipt)
        except ValueError as error:
            if rejecting:
                continue
            return Outcome.NEEDS_INFO, f'The rule "{rule.name}" could not be checked: {error}'
        if matches and (rule.outcome == Outcome.NOT_REIMBURSABLE) == rejecting:
            return rule.outcome, rule.reason or rule.name
    return None


# ---------- Putting it together ----------

def _result(receipt: Receipt, line: Line, outcome: Outcome, reason: str,
            ref: str = "", allowed: float | None = None) -> AuditResult:
    return AuditResult(
        receipt_id=receipt.id, line_index=line.index, outcome=outcome, reason=reason,
        policy_ref=ref, claimed_amount=line.claimed, allowed_amount=allowed,
    )


def _find_rejection(receipt: Receipt, line: Line, receipts: list[Receipt], policy: Policy):
    """Return (reason, policy ref) if this line can never be paid, or None."""
    item = _check_item(line, policy)
    if item and item[0] == Outcome.NOT_REIMBURSABLE:
        return item[1], "P9"
    if _breakfast_already_paid(receipt, line, receipts):
        return "The hotel stay already includes breakfast on this day", "P4"
    if line.category == Category.INTERCITY_TRAVEL:
        allowed = policy.allowed_flight_classes + policy.allowed_train_classes
        travel_class = _travel_class(receipt.travel_class)
        if travel_class in PREMIUM_CLASSES and travel_class not in map(_travel_class, allowed):
            return f"{receipt.travel_class} is above the travel class the policy allows", "P7"
    if line.category == Category.LAUNDRY:
        nights, minimum = _trip_nights(receipt), policy.laundry_trip_longer_than_nights
        if nights is not None and nights <= minimum:
            return f"Laundry is only paid for trips longer than {minimum} nights", "P8"
    custom = _find_custom_rule(receipt, policy, rejecting=True)
    return (custom[1], "Custom") if custom else None


def _check_line(receipt: Receipt, line: Line, receipts: list[Receipt],
                policy: Policy, used: dict) -> AuditResult:
    rejection = _find_rejection(receipt, line, receipts, policy)
    if rejection:
        return _result(receipt, line, Outcome.NOT_REIMBURSABLE, *rejection, 0)

    problems = _general_problems(receipt, policy)
    problems += _category_problems(receipt, line.category, policy)
    item = _check_item(line, policy)
    if item:
        problems.append(("P9", item[1]))
    if problems:
        ref = next((ref for ref, _ in problems if ref), "")
        reason = ". ".join(message for _, message in problems)
        return _result(receipt, line, Outcome.NEEDS_INFO, reason, ref)

    result = _check_limit(line, receipt, policy, used)
    result = _check_no_receipt_cap(result, receipt, policy, used)

    custom = _find_custom_rule(receipt, policy, rejecting=False)
    if custom and result.outcome == Outcome.WITHIN_POLICY:
        return _result(receipt, line, custom[0], custom[1], "Custom")
    return result


def check_claims(receipts: list[Receipt], policy: Policy) -> list[AuditResult]:
    """Give every receipt line one outcome and a reason.

    Pass in receipts from all claims, so daily caps and duplicates work.
    allowed_amount is None when a person still has to decide.
    """
    duplicates = find_duplicates(receipts)
    by_id = {receipt.id: receipt for receipt in receipts}
    used = defaultdict(float)  # What has been spent from each shared limit
    results = []

    for receipt in receipts:
        for line in _split_into_lines(receipt):
            if receipt.id in duplicates:
                original = by_id[duplicates[receipt.id]]
                reason = (f"Looks like the same bill as {original.id} "
                          f"({original.vendor or 'unknown vendor'}, "
                          f"claimed by {original.employee_name})")
                results.append(_result(
                    receipt, line, Outcome.POSSIBLE_DUPLICATE, reason, "P10", 0))
            else:
                results.append(_check_line(receipt, line, receipts, policy, used))
    return results


def _decisions(results: list[AuditResult]) -> list[tuple]:
    return [(r.receipt_id, r.line_index, r.outcome, r.claimed_amount, r.allowed_amount)
            for r in results]


def update_results(claims: list[Claim],
                   results: list[AuditResult]) -> tuple[list[Claim], list[Claim]]:
    """Put new results into the claims. Return (changed claims, claims sent back).

    If the result of an approved or rejected claim changes, it goes back to
    Needs Review, because the decision was made on different results.
    """
    changed, sent_back = [], []
    for claim in claims:
        ids = {receipt.id for receipt in claim.receipts}
        new_results = [r for r in results if r.receipt_id in ids]
        if new_results == claim.results:
            continue
        decided = claim.status in (ClaimStatus.APPROVED, ClaimStatus.REJECTED)
        if decided and _decisions(new_results) != _decisions(claim.results):
            claim.status = ClaimStatus.NEEDS_REVIEW
            sent_back.append(claim)
        claim.results = new_results
        changed.append(claim)
    return changed, sent_back


def employees_needing_finance_head(receipts: list[Receipt], policy: Policy) -> list[tuple[str, str]]:
    """P12: return (employee, month) where the month's claims are above the limit.

    This is about a whole month, not one line, so it is not a line outcome.
    """
    totals, names = defaultdict(float), {}
    for receipt in receipts:
        month = (receipt.expense_date or receipt.submitted_on).strftime("%Y-%m")
        key = (_employee(receipt), month)
        names[key] = receipt.employee_name
        totals[key] += receipt.total_amount or 0
    return [(names[key], key[1]) for key, total in totals.items()
            if total > policy.finance_head_approval_above]
