"""The whole app, with OCR and the core system replaced by fakes."""
import json

import pytest
from fastapi.testclient import TestClient

from app import clauses, db, download, extract, pushes, worker
from app.main import app
from app.soap import SoapError

MEMBER = {"plan": "FAMILY", "name": "Asha Rao", "age": 40, "dob": "1986-01-01", "sum_insured": 500000, "start_date": "2020-01-01"}


def page(rows, name="scan.pdf"):
    lines = []
    for number, (left, right) in enumerate(rows):
        y = 50 + number * 40
        lines.append({"text": left, "box": [50, y, 300, y + 20], "y": y + 10})
        if right:
            lines.append({"text": right, "box": [700, y, 900, y + 20], "y": y + 10})
    return {"file": name, "page": 1, "width": 1000, "height": 1400, "image": "page-1-1.jpg", "lines": lines}


def documents(bill_number="CITY/2027/1001", admitted="2027-01-05", discharged="2027-01-05"):
    return [page([("City Hospital", None), ("DISCHARGE SUMMARY", None), ("Name:", "Asha Rao"), ("Age:", "41 years"),
                  ("Date of admission:", admitted), ("Date of discharge:", discharged), ("Diagnosis:", "Pneumonia (J18.9)")]),
            page([("City Hospital", None), ("FINAL BILL / INVOICE", None), ("Bill No:", bill_number), ("Patient:", "Asha Rao"),
                  ("Admitted:", admitted), ("Discharged:", discharged), ("Room:", "Single room @ Rs 8,000/day x 1"),
                  ("Particulars", "Amount (Rs)"), ("Room rent", "8,000.00"), ("Pharmacy", "2,000.00"), ("TOTAL", "10,000.00")])]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setenv("RUN_WORKER", "0")
    monkeypatch.setenv("EVAL_HOOK", "1")
    monkeypatch.setenv("OFFICERS", "asha:secret")
    monkeypatch.setenv("PUBLIC_URL", "")
    monkeypatch.setattr(worker, "download", lambda url: b"%PDF")
    monkeypatch.setattr(worker, "read_file", lambda *a: documents())
    monkeypatch.setattr(worker.core, "get_policy", lambda number: MEMBER)
    monkeypatch.setattr(worker.time, "sleep", lambda s: None)
    monkeypatch.setattr(clauses, "enabled", lambda: False)
    with TestClient(app) as c:
        yield c


def send(client, claim_id="A", network=True):
    reply = client.post("/api/eval/claims", json={"claim_id": claim_id, "policy_number": "P1",
                                                  "files": ["https://example.com/a.pdf"], "network": network})
    return reply.json()["status_url"]


def test_hook_gives_exactly_the_agreed_shape(client):
    url = send(client)
    assert client.get(url).json() == {"status": "queued"}
    worker.run_one()
    assert client.get(url).json() == {"status": "ready", "result": {
        "decision": "approve", "payable_amount": 10000, "claim_type": "daycare",
        "fields": {"patient_name": "Asha Rao", "admission_date": "2027-01-05", "discharge_date": "2027-01-05",
                   "diagnosis": "Pneumonia", "total_billed": 10000}, "fraud_flags": []}}


def test_hook_is_off_without_the_flag(client, monkeypatch):
    monkeypatch.setenv("EVAL_HOOK", "0")
    assert client.post("/api/eval/claims", json={"claim_id": "A", "policy_number": "P", "files": ["https://x.in/a"]}).status_code == 404


def test_only_the_later_claim_is_a_duplicate_and_a_resend_is_not(client):
    urls = [send(client, "A"), send(client, "A"), send(client, "B"), send(client, "A")]
    for _ in urls:
        worker.run_one()
    assert [client.get(u).json()["result"]["fraud_flags"] for u in urls] == [[], [], ["duplicate_bill"], []]


def test_core_down_is_retried_and_then_fails(client, monkeypatch):
    def down(number):
        raise SoapError("SYSTEM_BUSY")
    monkeypatch.setattr(worker.core, "get_policy", down)
    url = send(client)
    seen = []
    for _ in range(3):
        worker.run_one()
        seen.append(client.get(url).json()["status"])
    assert seen == ["queued", "queued", "failed"]


def test_unknown_policy_goes_to_an_officer(client, monkeypatch):
    def missing(number):
        raise SoapError("POLICY_NOT_FOUND")
    monkeypatch.setattr(worker.core, "get_policy", missing)
    url = send(client)
    worker.run_one()
    assert client.get(url).json()["result"]["decision"] == "query"


def login(client):
    client.post("/login", data={"name": "asha", "password": "secret"})


def test_pages_need_a_login(client):
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"
    login(client)
    assert client.get("/").status_code == 200


def test_network_then_override_then_push_once(client, monkeypatch):
    send(client, network=None)
    worker.run_one()
    login(client)
    assert json.loads(db.get_claim(1)["result"])["decision"] == "query"  # network unknown
    client.post("/claims/1/network", data={"network": "no"})
    assert json.loads(db.get_claim(1)["result"])["payable_amount"] == 8500
    client.post("/claims/1/decide", data={"action": "override", "decision": "partial", "amount": "8000"})
    assert db.get_claim(1)["final_decision"] is None  # a reason is needed
    client.post("/claims/1/decide", data={"action": "override", "decision": "partial", "amount": "8000", "reason": "Agreed rate"})
    assert (db.get_claim(1)["final_amount"], db.get_claim(1)["overridden"]) == (8000, 1)

    ids = []

    def submit(claim_id, decision, amount, remarks, request_id):
        ids.append(request_id)
        if len(ids) == 1:
            raise SoapError("SYSTEM_BUSY")
        return {"ReferenceNumber": "R1"}
    monkeypatch.setattr(pushes.core, "submit_decision", submit)
    monkeypatch.setattr(pushes.core, "get_status", lambda c: {"Status": "DECIDED", "ReferenceNumber": "R1", "PayableAmount": "8000"})
    pushes.send(1), pushes.send(1), pushes.send(1)
    assert len(ids) == 2 and ids[0] == ids[1]
    assert db.run("SELECT status FROM pushes")[0]["status"] == "confirmed"
    assert "overridden" in [a["event"] for a in db.run("SELECT event FROM audit")]


def test_audit_log_cannot_be_changed(client):
    db.log(None, "x", "y")
    with pytest.raises(Exception, match="cannot be changed"):
        db.run("DELETE FROM audit")


def test_private_links_are_refused():
    for url in ("http://127.0.0.1/a.pdf", "http://169.254.169.254/latest", "file:///etc/passwd"):
        with pytest.raises(download.BadFile):
            download.check_url(url)


def test_made_up_quotes_are_dropped():
    text = "Surgeon fees and OT charges are paid in the same proportion."
    assert clauses.is_quoted("OT charges are paid in the\nsame proportion.", text)
    assert not clauses.is_quoted("OT charges are never paid", text)


def test_indian_amounts_and_dates():
    assert [extract.parse_amount(t) for t in ("1,08,000.00", "Rs 450", "4.800.00", "abc")] == [108000, 450, 4800, None]
    assert [extract.parse_date(t) for t in ("05/01/2027", "5 Jan 2027", "2027-01-05", "2027-13-40")] == ["2027-01-05"] * 3 + [None]
