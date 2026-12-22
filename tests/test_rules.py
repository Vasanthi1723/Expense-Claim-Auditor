"""Automatic checks. Run with: python -m pytest"""

import json
from datetime import date

import pytest

from core.database import DATA_FOLDER, load_default_policy, load_fake_receipts
from core.duplicates import find_duplicates
from core.models import Category, CustomRule, ItemKind, LineItem, Outcome, Policy, Receipt
from core.rules import check_claims, employees_needing_finance_head
from core.text_tools import rupees_from_words


def test_default_policy_loads():
    policy = load_default_policy()
    assert policy.hotel_per_night.tier_1 == 5500
    assert policy.meals_per_day.tier_3 == 600


def test_fake_receipt_ids_are_unique():
    ids = [receipt.id for receipt in load_fake_receipts()]
    assert len(ids) == len(set(ids))


def test_fake_receipt_amounts_add_up():
    for receipt in load_fake_receipts():
        if receipt.total_amount is None:
            continue
        lines = sum(item.amount for item in receipt.line_items)
        assert lines == pytest.approx(receipt.amount_before_gst), receipt.id
        total = receipt.amount_before_gst + receipt.gst_amount
        assert total == pytest.approx(receipt.total_amount), receipt.id


def test_fake_receipts_cover_every_outcome():
    text = (DATA_FOLDER / "fake_receipts.json").read_text(encoding="utf-8")
    found = {Outcome(e["outcome"]) for case in json.loads(text) for e in case["expected"]}
    assert found == set(Outcome)


# ---------- The 12 fake receipts ----------

CASES = json.loads((DATA_FOLDER / "fake_receipts.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["receipt"]["id"])
def test_fake_receipt_gets_expected_outcome(case):
    results = check_claims(load_fake_receipts(), load_default_policy())
    mine = [r for r in results if r.receipt_id == case["receipt"]["id"]]
    actual = [
        {"line_index": r.line_index, "outcome": r.outcome.value, "policy_ref": r.policy_ref}
        for r in mine
    ]
    assert actual == case["expected"]
    assert all(r.reason for r in mine)


# ---------- Helpers for the edge cases ----------

@pytest.fixture
def policy():
    return load_default_policy()


def make(id="T1", item="Lunch", **changes):
    """A valid Hyderabad meal of Rs 500. Each test changes only what it needs."""
    details = dict(
        id=id, employee_name="Asha Rao", submitted_on=date(2026, 12, 20),
        vendor=f"Vendor {id}", bill_number=f"B-{id}", expense_date=date(2026, 12, 10),
        category=Category.MEAL, city="Hyderabad", total_amount=500,
        business_purpose="Test project",
    )
    details.update(changes)
    if "line_items" not in changes:
        details["line_items"] = [LineItem(description=item, amount=details["total_amount"])]
    return Receipt(**details)


def make_hotel(**changes):
    details = dict(
        category=Category.HOTEL, item="Room", total_amount=5000, gst_amount=0,
        amount_before_gst=5000, nights=1, check_in_date=date(2026, 12, 9),
        guest_name="Ms. Asha Rao", company_gstin="36ABCDE1234F1Z5",
    )
    details.update(changes)
    return make(**details)


def outcomes(receipts, policy):
    return [r.outcome for r in check_claims(receipts, policy)]


# ---------- Limits and daily caps ----------

def test_empty_list(policy):
    assert check_claims([], policy) == []


def test_exactly_at_limit_is_allowed(policy):
    assert outcomes([make(total_amount=1000)], policy) == [Outcome.WITHIN_POLICY]
    assert outcomes([make(total_amount=1000.01)], policy) == [Outcome.OVER_LIMIT]


def test_daily_cap_adds_bills_and_allows_the_remainder(policy):
    results = check_claims([make("A", total_amount=700), make("B", total_amount=700)], policy)
    assert [r.allowed_amount for r in results] == [700, 300]
    assert results[1].outcome == Outcome.OVER_LIMIT


def test_daily_cap_is_separate_for_each_day_and_employee(policy):
    receipts = [
        make("A", total_amount=900),
        make("B", total_amount=900, expense_date=date(2026, 12, 11)),
        make("C", total_amount=900, employee_name="Meena Iyer"),
    ]
    assert outcomes(receipts, policy) == [Outcome.WITHIN_POLICY] * 3


def test_duplicate_does_not_use_the_daily_cap(policy):
    receipts = [make("A"), make("B", vendor="Vendor A", bill_number="B-A"), make("C")]
    assert outcomes(receipts, policy) == [
        Outcome.WITHIN_POLICY, Outcome.POSSIBLE_DUPLICATE, Outcome.WITHIN_POLICY]


@pytest.mark.parametrize("city, outcome", [
    ("Hyderabad", Outcome.WITHIN_POLICY),
    ("pune, Maharashtra", Outcome.WITHIN_POLICY),
    ("Warangal", Outcome.OVER_LIMIT),  # Not listed, so Tier 3
    ("హైదరాబాద్", Outcome.NEEDS_INFO),
    (None, Outcome.NEEDS_INFO),
])
def test_city_tiers(policy, city, outcome):
    assert outcomes([make(total_amount=700, city=city)], policy) == [outcome]


def test_changing_a_limit_changes_the_result(policy):
    policy.meals_per_day.tier_1 = 400
    assert outcomes([make()], policy) == [Outcome.OVER_LIMIT]


def test_local_travel_daily_cap(policy):
    cabs = [make(i, category=Category.LOCAL_TRAVEL, total_amount=800) for i in "AB"]
    assert outcomes(cabs, policy) == [Outcome.WITHIN_POLICY, Outcome.OVER_LIMIT]


def test_hotel_limit_ignores_gst(policy):
    hotel = make_hotel(total_amount=5775, amount_before_gst=5500, gst_amount=275)
    assert outcomes([hotel], policy) == [Outcome.WITHIN_POLICY]


def test_hotel_food_and_discount_lines(policy):
    hotel = make_hotel(
        total_amount=5900, amount_before_gst=5900,
        line_items=[LineItem(description="Room tariff", amount=5000),
                    LineItem(description="Room service dinner", amount=1200),
                    LineItem(description="Discount", amount=-300)])
    results = check_claims([hotel], policy)
    assert [r.policy_ref for r in results] == ["P3", "P4", "P3"]
    assert results[1].outcome == Outcome.OVER_LIMIT
    assert sum(r.claimed_amount for r in results) == pytest.approx(5900)


@pytest.mark.parametrize("change", [
    {"company_gstin": None}, {"company_gstin": "29XXXXX0000X1Z1"},
    {"guest_name": None}, {"guest_name": "Vikram Singh"},
    {"nights": None}, {"gst_amount": None, "amount_before_gst": None},
])
def test_hotel_missing_details(policy, change):
    assert outcomes([make_hotel(**change)], policy) == [Outcome.NEEDS_INFO]


def test_breakfast_is_allowed_on_check_in_day(policy):
    hotel = make_hotel(id="H", breakfast_included=True)
    before = make("A", meal_type="Breakfast", expense_date=date(2026, 12, 9))
    after = make("B", meal_type="Breakfast", expense_date=date(2026, 12, 10))
    assert outcomes([hotel, before, after], policy)[1:] == [
        Outcome.WITHIN_POLICY, Outcome.NOT_REIMBURSABLE]


def test_client_meal(policy):
    meal = dict(category=Category.CLIENT_MEAL, total_amount=4000)
    assert outcomes([make(**meal)], policy) == [Outcome.NEEDS_INFO]
    assert outcomes([make(attendees=["A", "B"], **meal)], policy) == [Outcome.OVER_LIMIT]
    assert outcomes([make(attendees=["A", "B", "C"], **meal)], policy) == [Outcome.WITHIN_POLICY]
    assert outcomes([make(attendees=["A", "B"], approval_reference="M-1", **meal)],
                    policy) == [Outcome.WITHIN_POLICY]


@pytest.mark.parametrize("travel_class, amount, approval, outcome", [
    ("Economy Class", 9000, None, Outcome.WITHIN_POLICY),
    ("Economy", 12000, "AP-7", Outcome.WITHIN_POLICY),
    ("Business", 9000, None, Outcome.NOT_REIMBURSABLE),
    ("2A", 12000, None, Outcome.WITHIN_POLICY),
    ("1st AC", 3000, None, Outcome.NOT_REIMBURSABLE),
    ("Volvo", 900, None, Outcome.NEEDS_INFO),
    (None, 900, None, Outcome.NEEDS_INFO),
])
def test_intercity_travel(policy, travel_class, amount, approval, outcome):
    trip = make(item="Ticket", category=Category.INTERCITY_TRAVEL, total_amount=amount,
                travel_class=travel_class, approval_reference=approval)
    assert outcomes([trip], policy) == [outcome]


@pytest.mark.parametrize("nights, amount, outcome", [
    (4, 400, Outcome.WITHIN_POLICY), (4, 450, Outcome.OVER_LIMIT),
    (3, 100, Outcome.NOT_REIMBURSABLE), (None, 100, Outcome.NEEDS_INFO),
])
def test_laundry(policy, nights, amount, outcome):
    receipt = make(item="Laundry", category=Category.LAUNDRY,
                   total_amount=amount, trip_nights=nights)
    assert outcomes([receipt], policy) == [outcome]


def test_claims_without_a_receipt(policy):
    small = [make(str(day), has_receipt=False, total_amount=200, vendor=None, bill_number=None,
                  expense_date=date(2026, 12, day)) for day in range(1, 7)]
    assert outcomes(small, policy) == [Outcome.WITHIN_POLICY] * 5 + [Outcome.OVER_LIMIT]
    assert outcomes([make(has_receipt=False, total_amount=201)], policy) == [Outcome.NEEDS_INFO]


# ---------- Missing or contradictory details ----------

@pytest.mark.parametrize("change", [
    {"total_amount": None}, {"total_amount": 0}, {"expense_date": None},
    {"vendor": "  "}, {"category": None}, {"business_purpose": None},
    {"category": Category.OTHER},
    {"expense_date": date(2026, 12, 21)},  # After submission
    {"amount_before_gst": 400, "gst_amount": 50},  # Does not add up to 500
    {"line_items": [LineItem(description="Lunch", amount=300)]},
    {"amount_in_words": "Rupees four hundred only"},
    {"amount_in_words": "unclear text"},
])
def test_unclear_receipts_need_info(policy, change):
    result = check_claims([make(**change)], policy)[0]
    assert result.outcome == Outcome.NEEDS_INFO
    assert result.reason
    assert result.allowed_amount is None


def test_claim_window(policy):
    assert outcomes([make(expense_date=date(2026, 11, 20))], policy) == [Outcome.WITHIN_POLICY]
    assert outcomes([make(expense_date=date(2026, 11, 19))], policy) == [Outcome.NEEDS_INFO]
    late = make(expense_date=date(2026, 11, 19), approval_reference="M-2")
    assert outcomes([late], policy) == [Outcome.WITHIN_POLICY]


@pytest.mark.parametrize("text, amount", [
    ("Rupees one thousand two hundred only", 1200),
    ("Rupees Twenty-Five Thousand Four Hundred and Sixty Only", 25460),
    ("One lakh five thousand rupees and fifty paise", 105000),
    ("Rupees one hundred and paise fifty only", 100),
    ("दो हज़ार एक सौ रुपये मात्र", 2100),
    ("पांच हजार पचहत्तर रुपये", 5075),
    ("రెండు వేల మూడు వందల యాభై రూపాయలు మాత్రమే", 2350),
    ("వెయ్యి నూట ఇరవై ఐదు రూపాయలు", 1125),
    ("something else", None), ("", None),
])
def test_amount_in_words(text, amount):
    assert rupees_from_words(text) == amount


# ---------- Words that are not reimbursable ----------

@pytest.mark.parametrize("item, outcome", [
    ("2 Beers", Outcome.NOT_REIMBURSABLE),
    ("Mini-bar", Outcome.NOT_REIMBURSABLE),
    ("Traffic fine", Outcome.NOT_REIMBURSABLE),
    ("Penalties", Outcome.NOT_REIMBURSABLE),
    ("Personal shopping", Outcome.NOT_REIMBURSABLE),
    ("बीयर", Outcome.NOT_REIMBURSABLE),
    ("మద్యం", Outcome.NOT_REIMBURSABLE),
    ("Fine dining dinner", Outcome.WITHIN_POLICY),
    ("Refined flour roti", Outcome.WITHIN_POLICY),
    ("Swine curry", Outcome.WITHIN_POLICY),
    ("Non-alcoholic beer", Outcome.WITHIN_POLICY),
    ("Ginger beer", Outcome.WITHIN_POLICY),
    ("Ginger beer and whisky", Outcome.NOT_REIMBURSABLE),
    ("Personal pan pizza", Outcome.WITHIN_POLICY),
    ("Extra fine blend", Outcome.NEEDS_INFO),
])
def test_forbidden_words_use_context(policy, item, outcome):
    assert outcomes([make(item=item)], policy) == [outcome]


# ---------- Duplicates ----------

ORIGINAL = dict(vendor="Green Bowl Kitchen", bill_number="GB-1290")


@pytest.mark.parametrize("change, is_duplicate", [
    ({}, True),
    ({"bill_number": "gb 1290", "vendor": "GREEN BOWL KITCHN"}, True),
    ({"bill_number": None}, True),  # Same vendor, date and amount
    ({"vendor": None}, True),  # Same number, date and amount
    ({"employee_name": "Meena Iyer"}, True),
    ({"total_amount": 400}, True),  # Same vendor and bill number
    ({"vendor": "City Cabs", "total_amount": 90}, False),  # Number reused by another shop
    ({"bill_number": "GB-1291"}, True),  # Same vendor, date and amount
    ({"bill_number": "GB-1291", "vendor": "Green Bowl Kitchen 2"}, False),
    ({"bill_number": "GB-1291", "total_amount": 90}, False),
    ({"bill_number": None, "expense_date": date(2026, 12, 11)}, False),
])
def test_duplicates(change, is_duplicate):
    copy = make("B", **{**ORIGINAL, **change})
    assert find_duplicates([make("A", **ORIGINAL), copy]) == ({"B": "A"} if is_duplicate else {})


def test_blank_bill_numbers_do_not_match():
    receipts = [make("A", bill_number="N/A"), make("B", bill_number="N/A", total_amount=90)]
    assert find_duplicates(receipts) == {}


def test_first_submitted_bill_is_the_original():
    later = make("A", **ORIGINAL)
    earlier = make("B", submitted_on=date(2026, 12, 12), **ORIGINAL)
    assert find_duplicates([later, earlier]) == {"A": "B"}


# ---------- Rules added in the app ----------

def add_rule(policy, **changes):
    details = dict(name="Test rule", field="total_amount", operator=">", value="300",
                   outcome=Outcome.NEEDS_INFO, reason="Ask the manager")
    details.update(changes)
    policy.custom_rules.append(CustomRule(**details))


@pytest.mark.parametrize("change, outcome", [
    ({}, Outcome.NEEDS_INFO),
    ({"value": 600}, Outcome.WITHIN_POLICY),
    ({"enabled": False}, Outcome.WITHIN_POLICY),
    ({"category": Category.HOTEL}, Outcome.WITHIN_POLICY),
    ({"outcome": Outcome.NOT_REIMBURSABLE}, Outcome.NOT_REIMBURSABLE),
    ({"field": "city", "operator": "=", "value": "hyderabad"}, Outcome.NEEDS_INFO),
    ({"field": "travel_class", "operator": "is missing", "value": None}, Outcome.NEEDS_INFO),
    ({"field": "expense_date", "value": "2026-12-01"}, Outcome.NEEDS_INFO),
])
def test_custom_rules(policy, change, outcome):
    add_rule(policy, **change)
    assert outcomes([make()], policy) == [outcome]


@pytest.mark.parametrize("change", [
    {"field": "wrong_name"}, {"operator": "?"}, {"value": "abc"}, {"value": None},
    {"field": "vendor"}, {"field": "wrong_name", "outcome": Outcome.NOT_REIMBURSABLE},
])
def test_broken_custom_rule_is_reported_not_ignored(policy, change):
    add_rule(policy, **change)
    result = check_claims([make()], policy)[0]
    assert result.outcome == Outcome.NEEDS_INFO
    assert "could not be checked" in result.reason


def test_custom_rule_cannot_relax_the_policy(policy):
    add_rule(policy, outcome=Outcome.WITHIN_POLICY)
    assert outcomes([make(total_amount=2000)], policy) == [Outcome.OVER_LIMIT]


def test_finance_head_is_needed_above_the_monthly_limit(policy):
    receipts = [make("A", total_amount=20000), make("B", total_amount=5000)]
    assert employees_needing_finance_head(receipts, policy) == []
    receipts.append(make("C", total_amount=1))
    assert employees_needing_finance_head(receipts, policy) == [("Asha Rao", "2026-12")]


# ---------- Unreadable line items ----------

def lines(*items):
    return [LineItem(description=text, amount=amount) for text, amount in items]


def test_unreadable_line_items_with_readable_total(policy):
    receipt = make(line_items=[], unreadable_fields=["line_items"])
    result = check_claims([receipt], policy)[0]
    assert result.outcome == Outcome.NEEDS_INFO
    assert "line items could not be read" in result.reason
    assert result.allowed_amount is None


def test_lines_that_look_complete_but_are_marked_unreadable(policy):
    # A line may be missing completely, so the mark matters on its own
    receipt = make(unreadable_fields=["line_items"])
    assert outcomes([receipt], policy) == [Outcome.NEEDS_INFO]


def test_all_line_items_readable(policy):
    receipt = make(line_items=lines(("Thali", 300), ("Juice", 200)))
    assert outcomes([receipt], policy) == [Outcome.WITHIN_POLICY] * 2


@pytest.mark.parametrize("description", ["Unreadable line", "???", "  "])
def test_unreadable_description_names_the_line(policy, description):
    receipt = make(line_items=lines(("Thali", 300), (description, 200)))
    results = check_claims([receipt], policy)
    assert [r.outcome for r in results] == [Outcome.NEEDS_INFO] * 2
    assert "description of line 2" in results[0].reason


def test_forbidden_item_with_unreadable_amount(policy):
    receipt = make(line_items=lines(("Thali", 300), ("Beer", None)),
                   unreadable_fields=["line_items"])
    results = check_claims([receipt], policy)
    assert [r.outcome for r in results] == [Outcome.NEEDS_INFO, Outcome.NOT_REIMBURSABLE]
    assert "amount of line 2 (Beer)" in results[0].reason


@pytest.mark.parametrize("items, line", [
    ([("Thali", None)], "line 1 (Thali)"),
    ([("Thali", 300), ("Juice", None)], "line 2 (Juice)"),
])
def test_missing_line_amount(policy, items, line):
    results = check_claims([make(line_items=lines(*items))], policy)
    assert {r.outcome for r in results} == {Outcome.NEEDS_INFO}
    assert line in results[0].reason


def test_partially_extracted_receipt_lists_every_problem(policy):
    receipt = make(vendor=None, total_amount=None, line_items=lines(("Unreadable line", None)),
                   unreadable_fields=["line_items", "total_amount", "vendor"])
    result = check_claims([receipt], policy)[0]
    assert result.outcome == Outcome.NEEDS_INFO
    for text in ("total amount", "vendor name", "description of line 1"):
        assert text in result.reason


@pytest.mark.parametrize("change, outcome", [
    ({}, Outcome.NEEDS_INFO),  # A food bill showing only a total could hide alcohol
    ({"category": Category.LOCAL_TRAVEL}, Outcome.WITHIN_POLICY),  # Cab bills have no items
    ({"has_receipt": False, "total_amount": 100}, Outcome.WITHIN_POLICY),
])
def test_bill_without_line_items(policy, change, outcome):
    assert outcomes([make(line_items=[], **change)], policy) == [outcome]


def test_unreadable_bill_does_not_use_the_daily_cap(policy):
    unclear = make("A", total_amount=900, unreadable_fields=["line_items"])
    assert outcomes([unclear, make("B", total_amount=900)], policy) == [
        Outcome.NEEDS_INFO, Outcome.WITHIN_POLICY]


def test_duplicate_is_still_reported_when_lines_are_unreadable(policy):
    copy = make("B", vendor="Vendor A", bill_number="B-A", unreadable_fields=["line_items"])
    assert outcomes([make("A"), copy], policy)[1] == Outcome.POSSIBLE_DUPLICATE


# ---------- Kinds of line item ----------

def check_item(policy, description, kind=None):
    item = LineItem(description=description, amount=500, kind=kind)
    return check_claims([make(line_items=[item])], policy)[0]


BRANDS = ["Kingfisher Premium", "KINGFISHER PREMIUM 650ML", "Old Monk Rum", "Breezer", "Marlboro",
          "Traffic challan", "Movie on demand", "Toiletries"]


@pytest.mark.parametrize("kind", [None, ItemKind.FOOD, ItemKind.OTHER])
@pytest.mark.parametrize("description", BRANDS)
def test_known_items_are_rejected_even_if_the_ai_is_wrong(policy, description, kind):
    result = check_item(policy, description, kind)
    assert (result.outcome, result.policy_ref) == (Outcome.NOT_REIMBURSABLE, "P9")
    assert description in result.reason


@pytest.mark.parametrize("description, kind", [
    ("Hoegaarden 330ml", ItemKind.ALCOHOL), ("Dunhill", ItemKind.TOBACCO),
    ("Bowling", ItemKind.ENTERTAINMENT), ("Face cream", ItemKind.PERSONAL_CARE),
    ("Overspeeding notice", ItemKind.FINE), ("స్థానిక పానీయం", ItemKind.ALCOHOL),
])
def test_unknown_names_use_the_ai_kind(policy, description, kind):
    assert check_item(policy, description, kind).outcome == Outcome.NOT_REIMBURSABLE


@pytest.mark.parametrize("description, kind", [
    ("Veg thali", ItemKind.FOOD), ("Ginger beer", ItemKind.FOOD), ("Rum cake", ItemKind.FOOD),
    ("Kingfisher mineral water", ItemKind.FOOD), ("Drum of water", ItemKind.FOOD),
    ("Delivery challan copy", ItemKind.SERVICE_CHARGE), ("Packing", ItemKind.SERVICE_CHARGE),
    ("Airport cab", ItemKind.TRAVEL), ("भोजन", ItemKind.FOOD), ("Virgin mojito", ItemKind.FOOD),
])
def test_normal_items_are_not_rejected(policy, description, kind):
    assert check_item(policy, description, kind).outcome == Outcome.WITHIN_POLICY


@pytest.mark.parametrize("description, kind", [
    ("Item 42", ItemKind.OTHER), ("Misc", ItemKind.OTHER),
    ("Ginger beer", ItemKind.ALCOHOL),  # The AI and the words disagree
    ("Kingfisher non-alcoholic", ItemKind.FOOD),
    ("Extra fine blend", ItemKind.FOOD),
])
def test_ambiguous_items_need_info(policy, description, kind):
    result = check_item(policy, description, kind)
    assert result.outcome == Outcome.NEEDS_INFO
    assert result.reason and result.allowed_amount is None


def test_safe_phrase_does_not_hide_a_real_drink(policy):
    assert check_item(policy, "Ginger beer, Old Monk", ItemKind.FOOD).outcome == (
        Outcome.NOT_REIMBURSABLE)


def test_policy_decides_which_kinds_are_paid(policy):
    policy.not_reimbursable_kinds = [ItemKind.ALCOHOL]
    assert check_item(policy, "Toiletries").outcome == Outcome.WITHIN_POLICY
    assert check_item(policy, "Breezer").outcome == Outcome.NOT_REIMBURSABLE


def test_older_saved_data_still_loads(policy):
    assert LineItem.model_validate({"description": "Lunch", "amount": 500}).kind is None
    assert check_item(policy, "Lunch").outcome == Outcome.WITHIN_POLICY
    old_policy = policy.model_dump(mode="json", exclude={"not_reimbursable_kinds"})
    assert Policy.model_validate(old_policy) == policy


@pytest.mark.parametrize("city", ["Gurgaon", "Gurugram", "Ghaziabad", "Faridabad", "Noida"])
def test_delhi_ncr_cities_are_tier_1(policy, city):
    result = check_claims([make(total_amount=1000, city=city)], policy)[0]
    assert result.outcome == Outcome.WITHIN_POLICY and "Tier 1" in result.reason
