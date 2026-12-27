from datetime import date

import pytest

from app.rules import adjudicate

BEFORE, AFTER = date(2026, 12, 31), date(2027, 1, 1)


def member(plan="FAMILY", age=40, si=500000, start="2020-01-01"):
    return {"plan": plan, "age": age, "sum_insured": si, "start_date": start}


def claim(items, admission=BEFORE, nights=2, treatment="Pneumonia", who=None, **more):
    discharge = date.fromordinal(admission.toordinal() + nights)
    return adjudicate([{"name": n, "amount": a} for n, a in items], admission, discharge, treatment,
                      who or member(), **more)


def test_gold_claim_003_room_rent_and_proportion():
    result = claim([("Room rent", 108000), ("Nursing charges", 4800), ("Doctor visit charges", 7200),
                    ("Pharmacy", 11100), ("Diagnostics", 4800), ("Consumables", 1200), ("Admission kit", 1200),
                    ("Cosmetic charges", 400), ("Attendant charges", 600)], nights=6,
                   who=member("SMART", 50, 1000000), room_text="Single room @ Rs 18,000/day x 6")
    assert (result["payable_amount"], result["decision"]) == (83767, "partial")
    assert result["clauses"] == ["4.1", "4.2", "5.1"]
    assert all(line["reason"] and line["clause"] for line in result["lines"])


def test_small_non_payables_still_approve():
    assert claim([("Pharmacy", 9900), ("Gloves", 100)])["decision"] == "approve"


def test_icu_has_its_own_limit():
    items = [("Room rent", 20000)]
    assert claim(items, room_text="ICU @ Rs 10,000/day x 2")["payable_amount"] == 20000
    assert claim(items, room_text="Single room @ Rs 10,000/day x 2")["payable_amount"] == 12000


def test_cataract_limit_then_senior_copay():
    result = claim([("Surgeon fees", 80000)], treatment="Cataract", who=member("SENIOR", 70))
    assert result["payable_amount"] == 24000  # 30,000 less 20%


def test_smart_copay_starts_at_61():
    assert claim([("Pharmacy", 10000)], who=member("SMART", 60))["payable_amount"] == 10000
    assert claim([("Pharmacy", 10000)], who=member("SMART", 61))["payable_amount"] == 9000


def test_sum_insured_is_the_ceiling():
    assert claim([("Pharmacy", 150000)], who=member(si=100000))["payable_amount"] == 100000


@pytest.mark.parametrize("start, treatment, decision", [
    ("2026-12-10", "Pneumonia", "reject"),              # inside 30 days
    ("2026-12-10", "Fracture of radius", "approve"),    # accidents skip the 30 days
    ("2026-12-01", "Pneumonia", "approve"),             # day 30: the wait is over
    ("2025-01-01", "Cataract", "reject"),               # inside 24 months
    ("2024-12-31", "Cataract", "approve"),              # exactly 24 months
    ("2025-01-01", "Inguinal hernia", "reject"),
])
def test_waiting_periods(start, treatment, decision):
    assert claim([("Pharmacy", 10000)], treatment=treatment, who=member(start=start))["decision"] == decision


# ---- Change request: admissions from 1 January 2027 ----

ROOM = [("Room rent", 12000), ("Nursing charges", 2000)]


def test_day_care_skips_the_room_limit_only_from_2027():
    old = claim(ROOM, BEFORE, nights=0, room_text="Single room @ Rs 12,000/day x 1", network=True)
    new = claim(ROOM, AFTER, nights=0, room_text="Single room @ Rs 12,000/day x 1", network=True)
    assert (old["claim_type"], old["payable_amount"], old["rules_version"]) == ("inpatient", 7000, "2026")
    assert (new["claim_type"], new["payable_amount"], new["rules_version"]) == ("daycare", 14000, "2027")


def test_day_care_words_in_the_summary_are_enough():
    result = claim(ROOM, AFTER, nights=1, day_care_text=True, network=True, room_text="Room @ Rs 12,000/day x 1")
    assert (result["claim_type"], result["payable_amount"]) == ("daycare", 14000)


def test_day_care_keeps_non_payables_sub_limit_and_waiting_period():
    items = [("Surgeon fees", 60000), ("Gloves", 500)]
    paid = claim(items, AFTER, nights=0, treatment="Cataract", network=True)
    assert paid["payable_amount"] == 35000 and paid["clauses"] == ["4.3", "5.1"]
    new_member = member(start="2026-06-01")
    assert claim(items, AFTER, nights=0, treatment="Cataract", who=new_member)["decision"] == "reject"


@pytest.mark.parametrize("who, admission, network, expected", [
    (member("SENIOR", 70), AFTER, False, 35000),   # the brief's example: 20 + 15, held to 30
    (member("SENIOR", 70), BEFORE, False, 40000),  # old rules: 20 only
    (member("SENIOR", 70), AFTER, True, 40000),
    (member("SMART", 65), AFTER, False, 37500),    # 10 + 15
    (member("SMART", 40), AFTER, False, 42500),    # 15 only
    (member("FAMILY", 70), AFTER, False, 42500),
])
def test_non_network_copay(who, admission, network, expected):
    assert claim([("Pharmacy", 50000)], admission, who=who, network=network)["payable_amount"] == expected


def test_unknown_network_is_a_question_only_from_2027():
    assert claim([("Pharmacy", 100)], AFTER, network=None)["checks"]
    assert not claim([("Pharmacy", 100)], BEFORE, network=None)["checks"]
