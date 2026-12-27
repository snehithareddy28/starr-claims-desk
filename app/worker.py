"""The background worker: takes queued claims one at a time, oldest first.

One at a time matters twice: OCR is heavy, and a duplicate bill can only be
spotted if the earlier claim is finished before the later one starts.
"""
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pymupdf

from app import clauses, db
from app.download import BadFile, download, file_type
from app.extract import extract, read_file
from app.fraud import bill_keys
from app.pipeline import assess
from app.soap import SoapError, core

MAX_ATTEMPTS = 3
log = logging.getLogger("worker")


def step(row, text, progress):
    db.update_claim(row, step=text, progress=progress)


def folder(row):
    path = db.DATA / "claims" / str(row)
    path.mkdir(parents=True, exist_ok=True)
    return path


def find_member(policy_number):
    """Return (member, problem). A policy that doesn't exist is for an officer to sort out."""
    try:
        return core.get_policy(policy_number), None
    except SoapError as error:
        if error.code == "POLICY_NOT_FOUND":
            return None, f"Policy {policy_number} is not in the core system"
        raise  # the core is down: the whole claim is tried again later


def process(row):
    claim, started = db.get_claim(row), time.time()
    timings = {}
    with ThreadPoolExecutor(1) as pool:
        member_job = pool.submit(find_member, claim["policy_number"])  # slow, so ask while we read

        pages, files = [], db.run("SELECT * FROM files WHERE claim=? ORDER BY id", row)
        for number, f in enumerate(files, 1):
            step(row, f"Reading file {number} of {len(files)}", int(80 * (number - 1) / len(files)))
            path = f["path"]
            if not path:
                data = download(f["url"])
                path = str(folder(row) / f"{number}{file_type(data)}")
                with open(path, "wb") as out:
                    out.write(data)
                db.run("UPDATE files SET path=? WHERE id=?", path, f["id"])
            try:
                read = read_file(path, folder(row), f"page-{number}")
            except pymupdf.FileDataError:  # damaged file; other errors (like low memory) get another try
                raise BadFile(f"{f['name']} is damaged and could not be opened")
            for page in read:
                page["file"] = f["name"]
            pages += read
        timings["read"] = round(time.time() - started, 1)

        step(row, "Checking the policy", 85)
        waiting = time.time()
        member, problem = member_job.result()
        timings["policy_wait"] = round(time.time() - waiting, 1)

    step(row, "Applying rules and fraud checks", 95)
    extraction = extract(pages)
    db.run("DELETE FROM bills WHERE claim=?", row)
    for key in bill_keys(extraction):
        db.run("INSERT OR IGNORE INTO bills (claim, claim_id, bill_key) VALUES (?,?,?)", row, claim["claim_id"], key)
    db.update_claim(row, extraction=json.dumps(extraction), member=json.dumps(member) if member else None)

    # Take the network status from what officers have said about this hospital before.
    if claim["network"] is None and extraction["bills"]:
        known = db.run("SELECT network FROM hospitals WHERE name=?", extraction["bills"][0]["hospital"])
        if known:
            db.update_claim(row, network=known[0]["network"])
    timings["total"] = round(time.time() - started, 1)
    decide(row, "system", problem)
    db.update_claim(row, status="ready", step="Ready", progress=100, ready_at=db.now(), error=None,
                    timings=json.dumps(timings))


def decide(row, actor, member_problem=None):
    """Work out the result from what is saved. Also used when an officer sets the network status."""
    claim = db.get_claim(row)
    # A bill belongs to the first claim that used it. Any other claim id with that bill is a duplicate,
    # but sending the original claim again is not.
    first_users = db.run(
        "SELECT claim_id, MIN(claim) FROM bills WHERE bill_key IN (SELECT bill_key FROM bills WHERE claim=?) "
        "AND claim<=? GROUP BY bill_key", row, row)
    duplicates = sorted({r["claim_id"] for r in first_users} - {claim["claim_id"]})
    member = json.loads(claim["member"]) if claim["member"] else None
    network = None if claim["network"] is None else bool(claim["network"])
    result = assess(json.loads(claim["extraction"]), member, network, duplicates, member_problem)
    db.update_claim(row, result=json.dumps(result), explanation=None)
    db.log(row, actor, "assessed", decision=result["decision"], payable_amount=result["payable_amount"],
           claim_type=result["claim_type"], rules_version=result["rules_version"], network=network,
           fraud_flags=result["fraud_flags"], reason=result["reason"])


def run_one():
    """Do the next piece of work. Returns False when there is nothing to do."""
    queued = db.run("SELECT id, attempts FROM claims WHERE status='queued' ORDER BY id LIMIT 1")
    if queued:
        row, attempt = queued[0]["id"], queued[0]["attempts"] + 1
        db.update_claim(row, status="processing", attempts=attempt)
        try:
            process(row)
        except Exception as error:
            log.exception("claim %s, attempt %s", row, attempt)
            final = attempt >= MAX_ATTEMPTS or isinstance(error, BadFile)
            db.update_claim(row, status="failed" if final else "queued", error=str(error)[:300],
                            step="Failed" if final else f"Will try again (attempt {attempt} failed)")
            db.log(row, "system", "attempt_failed", attempt=attempt, error=str(error)[:300], final=final)
            if not final:
                time.sleep(3 * attempt)
        return True

    # Nobody is waiting, so write clause explanations for finished claims.
    unexplained = db.run("SELECT id FROM claims WHERE status='ready' AND explanation IS NULL ORDER BY id LIMIT 1")
    if unexplained and clauses.enabled():
        clauses.explain_claim(unexplained[0]["id"])
        return True
    return False


def loop():
    # Claims cut off by a restart go back in the queue.
    db.run("UPDATE claims SET status='queued', step='Restarted' WHERE status='processing'")
    while True:
        try:
            if not run_one():
                time.sleep(0.5)
        except Exception:
            log.exception("worker error")
            time.sleep(2)


def start():
    threading.Thread(target=loop, daemon=True, name="worker").start()
