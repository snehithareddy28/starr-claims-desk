from app.fraud import bill_keys, find_fraud

MEMBER = {"name": "Anita Iyer", "dob": "1966-08-02"}


def seen(value, kind="bill"):
    return {"value": value, "kind": kind}


def extraction(name="Anita lyer", age=60, admitted="2026-11-05", discharged="2026-11-07", total=300, number="SUN/2026/84995"):
    items = [{"name": n, "amount": a} for n, a in (("Pharmacy", 100), ("Implants", 100), ("Diagnostics", 50), ("Gloves", 50))]
    return {"seen": {"names": [seen(name)], "ages": [seen(age)], "admissions": [seen(admitted)], "discharges": [seen(discharged)]},
            "bills": [{"items": items, "total": {"value": total}, "number": number, "hospital": "Sunrise Hospital"}],
            "fields": {"admission_date": seen(admitted), "discharge_date": seen(discharged)}}


def test_clean_claim_has_no_flags_even_when_ocr_reads_iyer_as_lyer():
    assert find_fraud(extraction(), MEMBER, []) == {}


def test_each_flag():
    assert list(find_fraud(extraction(), MEMBER, ["CLM9"])) == ["duplicate_bill"]
    assert list(find_fraud(extraction(discharged="2026-11-01"), MEMBER, [])) == ["impossible_dates"]
    assert list(find_fraud(extraction(total=999), MEMBER, [])) == ["total_mismatch"]
    assert list(find_fraud(extraction(name="Ramesh Gupta"), MEMBER, [])) == ["name_age_mismatch"]
    assert list(find_fraud(extraction(age=35), MEMBER, [])) == ["name_age_mismatch"]


def test_documents_that_disagree_on_a_date():
    e = extraction()
    e["seen"]["admissions"].append(seen("2026-11-03", "discharge"))
    assert list(find_fraud(e, MEMBER, [])) == ["impossible_dates"]


def test_a_changed_bill_number_still_matches_on_contents():
    a, b = bill_keys(extraction()), bill_keys(extraction(number="SUN/2026/11111"))
    assert a[0] != b[0] and a[1] == b[1]
