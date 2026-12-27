"""Four fraud checks. Each returns plain-language reasons, so an officer can judge them.

A flag never rejects a claim. It sends the claim to an officer.
"""
from datetime import date

from app.extract import alike, squash
from app.rules import age_on


def same_letters(text):
    """OCR mixes up letters that look the same (Iyer/lyer, O/0), so treat them as equal."""
    return squash(text).translate(str.maketrans("il1o0s5", "iiiooss"))


def bill_keys(extraction):
    """Two fingerprints per bill: its number, and its contents (in case the number was changed)."""
    keys = []
    dates = [(extraction["fields"][f] or {}).get("value") for f in ("admission_date", "discharge_date")]
    for bill in extraction["bills"]:
        hospital = same_letters(bill["hospital"])
        if len(squash(bill["number"])) >= 5:
            keys.append(f"number:{same_letters(bill['number'])}")
        if len(bill["items"]) >= 4 and all(dates):
            amounts = ",".join(str(i["amount"]) for i in bill["items"])
            keys.append(f"contents:{hospital}:{dates[0]}:{dates[1]}:{amounts}")
    return keys


def names_match(document_name, member_name, needed):
    a, b = same_letters(document_name), same_letters(member_name)
    return a == b or alike(a, b) >= needed


def find_fraud(extraction, member, duplicates):
    """Return {flag: [reasons]}. `duplicates` lists earlier claims that used the same bill."""
    flags = {}

    def flag(name, reason):
        if reason not in flags.setdefault(name, []):
            flags[name].append(reason)

    for other in duplicates:
        flag("duplicate_bill", f"The same bill was already used in claim {other}")

    seen = extraction["seen"]
    admissions = {s["value"] for s in seen["admissions"]}
    discharges = {s["value"] for s in seen["discharges"]}
    if admissions and discharges and min(discharges) < max(admissions):
        flag("impossible_dates", f"Discharge {min(discharges)} is before admission {max(admissions)}")
    for label, dates in (("admission", admissions), ("discharge", discharges)):
        if len(dates) > 1:
            flag("impossible_dates", f"Documents disagree on the {label} date: {', '.join(sorted(dates))}")

    for bill in extraction["bills"]:
        total, lines = (bill["total"] or {}).get("value"), sum(i["amount"] for i in bill["items"])
        if total is not None and total != lines:
            flag("total_mismatch", f"Bill total is ₹{total:,} but its lines add up to ₹{lines:,}")

    if member:
        for s in seen["names"]:
            # Handwriting is read less reliably, so prescriptions get more room for error.
            if not names_match(s["value"], member["name"], 0.6 if s["kind"] in ("prescription", "other") else 0.8):
                flag("name_age_mismatch", f"The {s['kind']} says '{s['value']}'; the policy is for {member['name']}")
        if admissions and member.get("dob"):
            expected = age_on(date.fromisoformat(member["dob"]), date.fromisoformat(min(admissions)))
            for s in seen["ages"]:
                if abs(s["value"] - expected) > 1:
                    flag("name_age_mismatch", f"The {s['kind']} says age {s['value']}; the policy says {expected}")
    return flags
