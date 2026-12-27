"""Our own cases for the 1 January 2027 change request.

    python -m evals.cases_2027

Each case is drawn as a PDF (a bill and a discharge summary) and goes through the whole
pipeline, OCR included. "Before" runs the same cases with the change switched off.
Expected amounts were worked out by hand from the policy wording; the sum is in "why".
"""
import json
from datetime import date
from pathlib import Path

import pymupdf

from app import rules
from app.extract import extract, read_file
from app.pipeline import assess
from app.rules import age_on

SAMPLES = Path("app/static/samples")

# plan, name, date of birth, sum insured, first policy start date (as the core system returns them)
MEMBERS = {
    "STH2401147": ("SMART", "Dinesh Naidu", "1985-12-10", 300000, "2022-06-07"),
    "STH2403219": ("SENIOR", "Venkat Iyer", "1956-02-14", 300000, "2022-07-27"),
    "STH2400407": ("SMART", "Sunita Pillai", "1960-10-17", 300000, "2022-07-29"),
    "STH2402405": ("SMART", "Venkat Pillai", "1976-04-23", 1000000, "2022-12-23"),
    "STH2400444": ("SENIOR", "Naveen Joshi", "1962-07-12", 500000, "2023-07-15"),
    "STH2400518": ("SMART", "Kavita Saxena", "1985-05-25", 1000000, "2023-01-24"),
    "STH2402923": ("SMART", "Naveen Menon", "1980-08-15", 300000, "2025-04-30"),
    "STH2402479": ("SMART", "Mohan Joshi", "1990-01-26", 500000, "2023-11-08"),
}

CASES = [
    dict(id="CR1", policy="STH2401147", dates=("2027-01-05", "2027-01-05"), diagnosis="Chronic kidney disease (N18.6)",
         procedure="Dialysis", room=8000, network=True, expect=("approve", 20100, "daycare"),
         items=[("Room rent", 8000), ("Nursing charges", 1600), ("Doctor visit charges", 2400), ("Pharmacy", 4500), ("Consumables", 3600)],
         why="Same-day stay, so no room limit: all 20,100 is payable"),
    dict(id="CR2", policy="STH2403219", dates=("2027-01-04", "2027-01-07"), diagnosis="Dengue fever (A90)",
         procedure="Medical management", room=4000, network=False, expect=("partial", 35000, "inpatient"),
         items=[("Room rent", 12000), ("Nursing charges", 3000), ("Doctor visit charges", 5000), ("Pharmacy", 20000), ("Diagnostics", 10000)],
         why="50,000 less 30% (20 + 15, held to 30)"),
    dict(id="CR3", policy="STH2400407", dates=("2027-01-10", "2027-01-11"), diagnosis="Carcinoma of breast (C50.9)",
         procedure="Chemotherapy", room=6000, network=False, day_care=True, expect=("partial", 37500, "daycare"),
         items=[("Room rent", 6000), ("Nursing charges", 2000), ("Doctor visit charges", 2000), ("Pharmacy", 40000)],
         why="'Day care' in the summary, so no room limit; 50,000 less 25% (10 for age + 15)"),
    dict(id="CR4", policy="STH2402405", dates=("2027-01-12", "2027-01-12"), diagnosis="Cataract (H25.9)",
         procedure="Phacoemulsification with IOL", room=9000, network=False, day_care=True, expect=("partial", 34000, "daycare"),
         items=[("Room rent", 9000), ("Surgeon fees", 45000), ("OT charges", 20000), ("Implants", 25000), ("Gloves", 500)],
         why="Cataract limit 40,000 still applies, less 15%"),
    dict(id="CR5", policy="STH2400444", dates=("2027-01-15", "2027-01-15"), diagnosis="Cataract (H25.9)",
         procedure="Phacoemulsification with IOL", room=None, network=False, expect=("partial", 21000, "daycare"),
         items=[("Surgeon fees", 40000), ("Implants", 20000), ("Pharmacy", 3000)],
         why="Cataract limit 30,000, less 30% (20 + 15, held to 30)"),
    dict(id="CR6", policy="STH2400518", dates=("2026-12-31", "2026-12-31"), diagnosis="Chronic kidney disease (N18.6)",
         procedure="Dialysis", room=15000, network=False, expect=("partial", 24000, "inpatient"),
         items=[("Room rent", 15000), ("Nursing charges", 3000), ("Pharmacy", 12000)],
         why="Last day of the old rules: room 10,000 + nursing 2,000 + pharmacy 12,000, no new co-pay"),
    dict(id="CR7", policy="STH2402923", dates=("2027-01-06", "2027-01-06"), diagnosis="Cataract (H25.9)",
         procedure="Phacoemulsification with IOL", room=None, network=True, expect=("reject", 0, "daycare"),
         items=[("Surgeon fees", 30000), ("Implants", 15000)],
         why="Day care does not skip the 24-month wait, which runs to 30 April 2027"),
    dict(id="CR8", policy="STH2402479", dates=("2027-01-02", "2027-01-05"), diagnosis="Pneumonia (J18.9)",
         procedure="Medical management", room=4000, network=True, expect=("approve", 23400, "inpatient"),
         items=[("Room rent", 12000), ("Nursing charges", 2400), ("Pharmacy", 9000)],
         why="Network hospital, ordinary stay: the change should make no difference"),
]


def member(case):
    plan, name, dob, sum_insured, start = MEMBERS[case["policy"]]
    return {"plan": plan, "name": name, "dob": dob, "sum_insured": sum_insured, "start_date": start,
            "age": age_on(date.fromisoformat(dob), date.fromisoformat(case["dates"][0]))}


def draw(case):
    """Make the PDF for a case, laid out like the ones in the claims pack."""
    path = SAMPLES / f"{case['id']}.pdf"
    who, (admitted, discharged) = member(case), case["dates"]
    nights = max((date.fromisoformat(discharged) - date.fromisoformat(admitted)).days, 1)
    doc = pymupdf.open()

    def sheet(title, facts):
        page, y = doc.new_page(), 60
        page.insert_text((50, y), "City Care Hospital", fontsize=16)
        page.insert_text((50, y + 30), title, fontsize=13)
        for label, text in facts:
            page.insert_text((50, y + 60), label, fontsize=11)
            page.insert_text((190, y + 60), text, fontsize=11)
            y += 20
        return page, y + 80

    sheet("DISCHARGE SUMMARY", [
        ("Name:", who["name"]), ("Age:", f"{who['age']} years"), ("Date of admission:", admitted),
        ("Date of discharge:", discharged), ("Diagnosis:", case["diagnosis"]), ("Procedure:", case["procedure"]),
        ("Course in hospital:", "Treated on a day care basis." if case.get("day_care") else "Recovery uneventful.")])
    facts = [("Bill No:", f"CCH/2027/{case['id']}77"), ("Bill Date:", discharged), ("Patient:", who["name"]),
             ("Age / Sex:", f"{who['age']} / {'F' if who['name'].split()[0] in ('Sunita', 'Kavita') else 'M'}"),
             ("Policy No:", case["policy"]), ("Admitted:", admitted), ("Discharged:", discharged)]
    if case["room"]:
        facts.append(("Room:", f"Single room @ Rs {case['room']:,}/day x {nights}"))
    page, y = sheet("FINAL BILL / INVOICE", facts)
    rows = [("Particulars", "Amount (Rs)")] + [(n, f"{a:,}.00") for n, a in case["items"]]
    for name, amount in rows + [("TOTAL", f"{sum(a for _, a in case['items']):,}.00")]:
        page.insert_text((50, y), name, fontsize=11)
        page.insert_text((430, y), amount, fontsize=11)
        y += 20
    SAMPLES.mkdir(parents=True, exist_ok=True)
    doc.save(path, deflate=True, no_new_id=True)
    return path


def run():
    extractions = {c["id"]: extract(read_file(draw(c))) for c in CASES}

    def results(change_date):
        real, rules.CHANGE_DATE = rules.CHANGE_DATE, change_date
        try:
            return {c["id"]: assess(extractions[c["id"]], member(c), c["network"]) for c in CASES}
        finally:
            rules.CHANGE_DATE = real

    return results(date(2999, 1, 1)), results(rules.CHANGE_DATE)


if __name__ == "__main__":
    before, after = run()
    short = lambda r: (r["decision"], r["payable_amount"], r["claim_type"])
    passed = {"before": 0, "after": 0}
    for c in CASES:
        old, new = short(before[c["id"]]), short(after[c["id"]])
        passed["before"] += old == c["expect"]
        passed["after"] += new == c["expect"]
        print(c["id"], "expected", c["expect"], "| before", old, "| after", new, "" if new == c["expect"] else "WRONG")
        if new != c["expect"]:
            print("   ", after[c["id"]]["reason"])
    print(json.dumps({"cases": len(CASES), **passed}))
