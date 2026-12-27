"""Join the steps: extracted fields + member details -> fraud flags + amount + decision."""
from datetime import date

from app.fraud import find_fraud, names_match
from app.rules import adjudicate

FLAG_TEXT = {
    "duplicate_bill": "Duplicate bill", "impossible_dates": "Impossible dates",
    "total_mismatch": "Bill total does not match its lines", "name_age_mismatch": "Name or age does not match",
}


def value(extraction, name):
    return (extraction["fields"][name] or {}).get("value")


def assess(extraction, member, network, duplicates=(), member_problem=None):
    """Decide a claim. Anything uncertain becomes a query for an officer, never a guess."""
    flags = find_fraud(extraction, member, duplicates)
    checks = list(extraction["problems"])
    if member_problem:
        checks.append(member_problem)

    items = [i for bill in extraction["bills"] for i in bill["items"]]
    admission, discharge = value(extraction, "admission_date"), value(extraction, "discharge_date")
    if member and items and admission and discharge:
        rooms = [b["room"]["value"] for b in extraction["bills"] if b["room"]]
        treatment = " ".join(filter(None, (value(extraction, "diagnosis"), value(extraction, "procedure"))))
        result = adjudicate(items, date.fromisoformat(admission), date.fromisoformat(discharge), treatment, member,
                            network, rooms[0] if rooms else None, extraction["day_care_text"])
        for line, item in zip(result["lines"], items):
            line["source"] = item["source"]
        checks += result.pop("checks")
    else:
        result = {"decision": "query", "payable_amount": 0, "total_billed": sum(i["amount"] for i in items),
                  "claim_type": "inpatient", "rules_version": None, "lines": [], "adjustments": [], "clauses": []}
        checks.append("The amount could not be worked out from what was read")

    result["rules_decision"] = result["decision"]  # what the rules alone would say
    if flags or checks:
        result["decision"] = "query"

    # Use the core system's spelling when the document clearly names the same person.
    name = value(extraction, "patient_name")
    if name and member and names_match(name, member["name"], 0.8):
        name = member["name"]
    result.update(
        fraud_flags=flags, checks=checks,
        fields={"patient_name": name, "admission_date": admission, "discharge_date": discharge,
                "diagnosis": value(extraction, "diagnosis"), "total_billed": result["total_billed"]})
    result["reason"] = explain(result)
    return result


def explain(result):
    """The decision in one or two plain sentences."""
    kind = "Day care claim" if result["claim_type"] == "daycare" else "Inpatient claim"
    parts = [f"{FLAG_TEXT[f]} (clause 7.4)" for f in result["fraud_flags"]] + result["checks"]
    parts += [a["reason"] + f" (clause {a['clause']})" for a in result["adjustments"]]
    for clause, text in (("3.1", None), ("3.2", None), ("4.1", "Room rent above the limit"),
                         ("5.1", "Non-payable items removed")):
        if clause in result["clauses"]:
            text = text or next(l["reason"] for l in result["lines"] if l["clause"] == clause)
            parts.append(f"{text} (clause {clause})")
    return f"{kind}. " + ("; ".join(parts) if parts else "Payable in full as per policy") + "."
