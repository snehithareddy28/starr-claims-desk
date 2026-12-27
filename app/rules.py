"""The rules engine: how much do we pay, and why?

Plain arithmetic, no AI. The same claim always gives the same amount.
The order follows the policy wording:

  waiting period -> non-payables -> room rent and its proportion
  -> cataract sub-limit -> sum insured -> co-pay
"""
import re
from calendar import monthrange
from datetime import date, timedelta

from app.extract import NON_PAYABLE, PROPORTIONATE, parse_amount, squash

# Terms of each plan, copied from the three policy PDFs.
PLANS = {
    "SMART":  {"room": lambda si: si * 0.01, "icu": lambda si: si * 0.02, "cataract": 40000, "copay": 10, "copay_age": 61},
    "FAMILY": {"room": lambda si: 6000,      "icu": lambda si: 12000,     "cataract": 35000, "copay": 0,  "copay_age": 0},
    "SENIOR": {"room": lambda si: 5000,      "icu": lambda si: 10000,     "cataract": 30000, "copay": 20, "copay_age": 0},
}

# What the 1 January 2027 change request switched on. Chosen by ADMISSION date,
# so a claim already in the queue keeps the rules it was admitted under.
CHANGE_DATE = date(2027, 1, 1)
RULES_2026 = {"version": "2026", "day_care": False, "non_network_copay": 0, "max_copay": 100}
RULES_2027 = {"version": "2027", "day_care": True, "non_network_copay": 15, "max_copay": 30}

WAIT_24_MONTHS = ["cataract", "inguinalhernia", "hernioplasty", "herniorrhaphy", "kneereplacement", "kneearthroplasty",
                  "hysterectomy", "kidneystone", "renalstone", "renalcalcul", "uretericstone", "uretericcalcul",
                  "urolithiasis", "nephrolithiasis", "lithotripsy"]
ACCIDENTS = ["fracture", "accident", "injury", "trauma", "burn", "dislocation", "laceration"]
DAY_CARE_TREATMENTS = ["cataract", "phaco", "dialysis", "chemotherapy", "lithotripsy", "tonsillectomy", "endoscop", "colonoscop"]

APPROVE_FROM = 0.95  # our assumption: gold approves at 98%+ and says partial at 91%


def rules_for(admission):
    return RULES_2027 if admission >= CHANGE_DATE else RULES_2026


def add_months(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def age_on(dob, day):
    return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))


def rupees(amount):
    return f"₹{amount:,.0f}"


def room_details(room_text, room_rent, nights):
    """'ICU @ Rs 5,400/day x 2' -> (5400, True). Falls back to rent divided by nights."""
    text = (room_text or "").replace(" ", "")
    match = re.search(r"([\d,.]+)/day", text, re.I)
    rate = parse_amount(match[1]) if match else None
    return rate or room_rent / max(nights, 1), "icu" in text.lower()


def adjudicate(items, admission, discharge, treatment, member, network=None, room_text=None, day_care_text=False):
    """Return the amount, a reason for every line, and anything an officer must check.

    items: [{"name", "amount"}]   admission, discharge: dates
    treatment: diagnosis and procedure as text   member: from the core system
    """
    plan, rules = PLANS[member["plan"]], rules_for(admission)
    treatment = squash(treatment)
    start = date.fromisoformat(member["start_date"])
    billed = sum(i["amount"] for i in items)
    checks, adjustments = [], []

    day_care = rules["day_care"] and (day_care_text or admission == discharge)
    claim_type = "daycare" if day_care else "inpatient"
    lines = [{"name": i["name"], "billed": i["amount"], "payable": i["amount"], "clause": "2.1",
              "reason": "Covered hospital expense"} for i in items]

    def finish(rejected=False):
        payable = max(0, sum(l["payable"] for l in lines) + sum(a["amount"] for a in adjustments))
        clauses = sorted({x["clause"] for x in lines + adjustments} - {"2.1"})
        if rejected or payable == 0:
            decision = "reject"
        else:
            decision = "approve" if payable >= billed * APPROVE_FROM else "partial"
        return {"decision": decision, "payable_amount": payable, "total_billed": billed, "claim_type": claim_type,
                "rules_version": rules["version"], "lines": lines, "adjustments": adjustments,
                "clauses": clauses, "checks": checks}

    # Waiting periods: nothing is payable.
    waiting = None
    if any(t in treatment for t in WAIT_24_MONTHS) and admission < add_months(start, 24):
        waiting = ("3.2", f"24-month waiting period runs until {add_months(start, 24)}")
    elif admission < start + timedelta(days=30) and not any(t in treatment for t in ACCIDENTS):
        waiting = ("3.1", f"30-day waiting period runs until {start + timedelta(days=30)}")
    if waiting:
        for line in lines:
            line.update(payable=0, clause=waiting[0], reason=waiting[1])
        return finish(rejected=True)

    # Before 2027 a same-day stay is only covered for day care procedures (clause 1.1).
    if admission == discharge and not rules["day_care"] and not any(t in treatment for t in DAY_CARE_TREATMENTS):
        checks.append("Stay is under 24 hours and the treatment is not a known day care procedure (clause 1.1)")

    # Non-payable items.
    for line in lines:
        if line["name"] in NON_PAYABLE:
            line.update(payable=0, clause="5.1", reason="Non-payable item")

    # Room rent limit, and the same proportion on nursing, doctors and theatre.
    room_lines = [l for l in lines if l["name"] in ("Room rent", "ICU charges")]
    if room_lines and not day_care:
        rent = sum(l["billed"] for l in room_lines)
        rate, icu = room_details(room_text, rent, (discharge - admission).days)
        icu = icu or all(l["name"] == "ICU charges" for l in room_lines)
        limit = plan["icu" if icu else "room"](member["sum_insured"])
        if rate > limit:
            share = limit / rate
            for line in lines:
                if line in room_lines:
                    line.update(payable=round(line["billed"] * share), clause="4.1",
                                reason=f"Room is {rupees(rate)} a day; the limit is {rupees(limit)}")
                elif line["name"] in PROPORTIONATE:
                    line.update(payable=round(line["billed"] * share), clause="4.2",
                                reason=f"Paid at {share:.1%}, the same proportion as the room rent")
    elif day_care:
        for line in room_lines:
            line["reason"] = "Day care: the room rent limit does not apply"

    subtotal = sum(l["payable"] for l in lines)

    def cap(limit, clause, reason):
        nonlocal subtotal
        if subtotal > limit:
            adjustments.append({"name": reason, "amount": limit - subtotal, "clause": clause, "reason": reason})
            subtotal = limit

    if "cataract" in treatment:
        cap(plan["cataract"], "4.3", f"Cataract sub-limit {rupees(plan['cataract'])}")
    cap(member["sum_insured"], "1.3", f"Sum insured {rupees(member['sum_insured'])}")

    # Co-pay comes last. The parts are added, then held to the maximum.
    age = age_on(date.fromisoformat(member["dob"]), admission) if member.get("dob") else member["age"]
    parts = []
    if plan["copay"] and age >= plan["copay_age"]:
        parts.append((plan["copay"], "age" if plan["copay_age"] else "plan"))
    if rules["non_network_copay"]:
        if network is None:
            checks.append("Hospital network status is unknown; it changes the co-pay")
        elif not network:
            parts.append((rules["non_network_copay"], "non-network hospital"))
    percent = min(sum(p for p, _ in parts), rules["max_copay"])
    if percent:
        why = f"Co-pay {percent}% (" + " + ".join(f"{p}% {name}" for p, name in parts) + ")"
        if sum(p for p, _ in parts) > percent:
            why = why[:-1] + f", held to the {percent}% maximum)"
        clause = "6.1" if any(name != "non-network hospital" for _, name in parts) else "CR-2027.2"
        adjustments.append({"name": f"Co-pay {percent}%", "amount": -round(subtotal * percent / 100),
                            "clause": clause, "reason": why})
    return finish()
