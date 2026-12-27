"""Send officer decisions to the core system, then check that it recorded the same thing.

The request id is saved before the first call. If we crash or time out, we send the same id
again and the core returns the first result, so a claim can never be submitted twice.
"""
import logging
import threading
import time
import uuid

from app import db
from app.soap import SoapError, core

log = logging.getLogger("pushes")


def queue_push(row):
    db.run("INSERT OR IGNORE INTO pushes (claim, request_id, status, updated_at) VALUES (?,?,'pending',?)",
           row, str(uuid.uuid4()), db.now())


def save(row, status, **more):
    names = "".join(f", {k}=?" for k in more)
    db.run(f"UPDATE pushes SET status=?, updated_at=?{names} WHERE claim=?", status, db.now(), *more.values(), row)


def send(row):
    push = db.run("SELECT * FROM pushes WHERE claim=?", row)[0]
    claim = db.get_claim(row)
    try:
        if not push["reference"]:
            reply = core.submit_decision(claim["claim_id"], claim["final_decision"], claim["final_amount"],
                                         claim["officer_reason"] or "Accepted as recommended", push["request_id"])
            save(row, "sent", reference=reply["ReferenceNumber"], error=None)
            db.log(row, "system", "sent_to_core", reference=reply["ReferenceNumber"], request_id=push["request_id"])
        reconcile(row)
    except SoapError as error:
        # The core refusing the request is permanent. Being busy or down is not.
        status = "refused" if error.code in ("INVALID_REQUEST", "POLICY_NOT_FOUND") else "pending"
        save(row, status, error=str(error)[:300])
        db.log(row, "system", "core_push_failed", error=str(error)[:300], will_retry=status == "pending")


def reconcile(row):
    """Compare what the core holds with what the officer decided."""
    push, claim = db.run("SELECT * FROM pushes WHERE claim=?", row)[0], db.get_claim(row)
    held = core.get_status(claim["claim_id"])
    same = (held.get("ReferenceNumber") == push["reference"]
            and float(held.get("PayableAmount") or -1) == float(claim["final_amount"]))
    save(row, "confirmed" if same else "mismatch", core_status=held.get("Status"), error=None if same else
         f"Core holds {held.get('ReferenceNumber') or 'no reference'}, amount {held.get('PayableAmount') or 'none'}")
    db.log(row, "system", "reconciled", matches=same, core=held.get("Status"), reference=held.get("ReferenceNumber"))


def loop():
    while True:
        try:
            for push in db.run("SELECT claim FROM pushes WHERE status IN ('pending','sent') ORDER BY updated_at"):
                send(push["claim"])
        except Exception:
            log.exception("push error")
        time.sleep(5)


def start():
    threading.Thread(target=loop, daemon=True, name="pushes").start()
