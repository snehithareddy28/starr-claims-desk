"""The officer's pages: log in, queue, upload, one claim, metrics."""
import hmac
import json
import os
import secrets
import statistics
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app import db, policies, pushes, worker
from app.download import MAX_BYTES, BadFile, file_type
from app.pipeline import FLAG_TEXT

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["rupees"] = lambda n: "" if n is None else f"₹{n:,.0f}"
MAX_FILES = 40


class LoginNeeded(Exception):
    pass


def users():
    """OFFICERS="asha:password,ravi:password" -> a dict."""
    return dict(pair.split(":", 1) for pair in os.getenv("OFFICERS", "").split(",") if ":" in pair)


def officer(request: Request):
    """Every page below depends on this: no login, no page."""
    name = request.session.get("officer")
    if name not in users():
        raise LoginNeeded()
    if request.method == "POST":  # stop other websites from posting as the officer
        origin = request.headers.get("origin")
        if origin and origin.split("://")[-1] != request.headers.get("host"):
            raise HTTPException(403, "This form was sent from another site")
    return name


def page(request, name, **values):
    return templates.TemplateResponse(request, name, {"officer": request.session.get("officer"),
                                                      "flag_text": FLAG_TEXT, **values})


def back_to(row, message=None):
    return RedirectResponse(f"/claims/{row}" + (f"?message={message}" if message else ""), 303)


# ---------- Login ----------

@router.get("/login")
def login_page(request: Request):
    return page(request, "login.html", error=None)


@router.post("/login")
def login(request: Request, name: str = Form(), password: str = Form()):
    expected = users().get(name, secrets.token_hex(8))
    if not hmac.compare_digest(password.encode(), expected.encode()):
        db.log(None, name[:50], "login_failed")
        return page(request, "login.html", error="That name and password don't match.")
    request.session["officer"] = name
    db.log(None, name, "login")
    return RedirectResponse("/", 303)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", 303)


# ---------- Queue and metrics ----------

def hours_between(start, end):
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 3600


def as_time(hours):
    if hours is None:
        return "–"
    return f"{hours * 3600:.0f} s" if hours < 1 / 30 else f"{hours * 60:.0f} min" if hours < 2 else f"{hours:.1f} h"


def metrics():
    claims = db.run("SELECT * FROM claims")
    ready = [c for c in claims if c["ready_at"]]
    decided = [c for c in claims if c["decided_at"]]
    middle = lambda rows, end: statistics.median(hours_between(c["created_at"], c[end]) for c in rows) if rows else None
    results = [json.loads(c["result"]) for c in ready if c["result"]]
    share = lambda n, total: f"{n / total:.0%}" if total else "–"
    in_time = sum(hours_between(c["created_at"], c["decided_at"]) <= 96 for c in decided)
    return {
        "Claims received": len(claims),
        "Waiting for an officer": sum(not c["decided_at"] for c in ready),
        "Decided": len(decided),
        "Typical time to a recommendation": as_time(middle(ready, "ready_at")),
        "Typical time to a decision": as_time(middle(decided, "decided_at")),
        "Decided within 4 days": share(in_time, len(decided)),
        "Overridden by officers": share(sum(c["overridden"] for c in decided), len(decided)),
        "Claims with a fraud flag": share(sum(bool(r["fraud_flags"]) for r in results), len(results)),
    }


@router.get("/")
def queue(request: Request, show: str = "open", name: str = Depends(officer)):
    where = {"open": "c.final_decision IS NULL", "decided": "c.final_decision IS NOT NULL"}.get(show, "1")
    rows = db.run(f"SELECT c.*, p.status AS push FROM claims c LEFT JOIN pushes p ON p.claim=c.id "
                  f"WHERE {where} ORDER BY c.id DESC LIMIT 300")
    claims = [{**dict(r), "result": json.loads(r["result"]) if r["result"] else None} for r in rows]
    # Claims with a question first, then the oldest first.
    claims.sort(key=lambda c: (not (c["result"] and c["result"]["decision"] == "query"), c["id"]))
    busy = any(c["status"] in ("queued", "processing") for c in claims)
    return page(request, "queue.html", claims=claims, metrics=metrics(), show=show, busy=busy)


# ---------- Upload ----------

@router.get("/upload")
def upload_page(request: Request, name: str = Depends(officer)):
    return page(request, "upload.html", error=None)


@router.post("/upload")
async def upload(request: Request, files: list[UploadFile], claim_id: str = Form(max_length=100),
                 policy_number: str = Form(max_length=100), network: str = Form("unknown"), name: str = Depends(officer)):
    error, saved = None, []
    if not claim_id.strip() or not policy_number.strip():
        error = "Enter a claim ID and a policy number."
    elif len(files) > MAX_FILES:
        error = f"Upload at most {MAX_FILES} files."
    else:
        folder = db.DATA / "uploads" / secrets.token_hex(8)
        folder.mkdir(parents=True)
        for number, f in enumerate(files, 1):
            data = await f.read(MAX_BYTES + 1)
            try:
                if len(data) > MAX_BYTES:
                    raise BadFile("The file is larger than 25 MB")
                path = folder / f"{number}{file_type(data)}"
            except BadFile as problem:
                error = f"{f.filename}: {problem}"
                break
            path.write_bytes(data)
            saved.append({"name": Path(f.filename or f"file-{number}").name, "path": str(path)})
    if error:
        return page(request, "upload.html", error=error)
    row = db.add_claim(claim_id.strip(), policy_number.strip().upper(),
                       {"yes": 1, "no": 0}.get(network), "upload", saved, name)
    return back_to(row)


# ---------- One claim ----------

def load(row):
    claim = db.get_claim(row)
    if not claim:
        raise HTTPException(404)
    data = dict(claim)
    for key in ("result", "extraction", "member", "explanation", "timings"):
        data[key] = json.loads(data[key]) if data[key] else None
    return data


@router.get("/claims/{row}")
def claim_page(request: Request, row: int, message: str = "", name: str = Depends(officer)):
    claim = load(row)
    push = db.run("SELECT * FROM pushes WHERE claim=?", row)
    history = [{**dict(a), "detail": json.loads(a["detail"])} for a in
               db.run("SELECT * FROM audit WHERE claim=? ORDER BY id", row)]
    wording = {}
    if claim["result"] and claim["member"]:
        used = claim["result"]["clauses"] + (["7.4"] if claim["result"]["fraud_flags"] else [])
        wording = {c: policies.clause_text(claim["member"]["plan"], c) for c in used}
    return page(request, "claim.html", claim=claim, push=push[0] if push else None, history=history,
                wording=wording, message=message[:200])


@router.get("/claims/{row}/pages/{image}")
def page_image(row: int, image: str, name: str = Depends(officer)):
    claim = load(row)
    if image not in [p["image"] for p in (claim["extraction"] or {"pages": []})["pages"]]:
        raise HTTPException(404)
    return FileResponse(db.DATA / "claims" / str(row) / image, media_type="image/jpeg")


@router.post("/claims/{row}/network")
def set_network(row: int, network: str = Form(), name: str = Depends(officer)):
    claim = load(row)
    if claim["status"] != "ready" or claim["final_decision"] or network not in ("yes", "no"):
        return back_to(row, "The network status can only be changed before a decision.")
    chosen = int(network == "yes")
    db.update_claim(row, network=chosen)
    if claim["extraction"]["bills"]:  # remember it for this hospital's next claim
        db.run("INSERT INTO hospitals VALUES (?,?) ON CONFLICT(name) DO UPDATE SET network=excluded.network",
               claim["extraction"]["bills"][0]["hospital"], chosen)
    db.log(row, name, "network_set", network=bool(chosen))
    worker.decide(row, name, None if claim["member"] else "The policy is not in the core system")
    return back_to(row, "Network status saved and the amount worked out again.")


@router.post("/claims/{row}/retry")
def retry(row: int, name: str = Depends(officer)):
    db.run("UPDATE claims SET status='queued', attempts=0, step='Waiting', error=NULL WHERE id=? AND status='failed'", row)
    db.log(row, name, "retry_requested")
    return back_to(row)


@router.post("/claims/{row}/decide")
def decide(row: int, action: str = Form(), decision: str = Form(""), amount: str = Form(""),
           reason: str = Form("", max_length=500), name: str = Depends(officer)):
    claim = load(row)
    if claim["status"] != "ready" or claim["final_decision"]:
        return back_to(row, "This claim can't be decided now.")
    result, reason = claim["result"], reason.strip()
    if action == "accept" and result["decision"] != "query":
        decision, final, override = result["decision"], result["payable_amount"], 0
    elif action == "override":
        override = 1
        amount = amount.replace(",", "").strip()
        final = 0 if decision in ("reject", "query") else int(amount) if amount.isdigit() else -1
        if decision not in ("approve", "partial", "reject", "query"):
            return back_to(row, "Choose a decision.")
        if not reason:
            return back_to(row, "Give a reason for your decision.")
        if decision in ("approve", "partial") and not 0 < final <= max(result["total_billed"], 1):
            return back_to(row, "The amount must be a whole number, more than 0 and not above the bill.")
    else:
        return back_to(row, "This claim needs your own decision and a reason.")
    # "AND final_decision IS NULL" means two officers clicking at once can't both decide.
    saved = db.run("UPDATE claims SET final_decision=?, final_amount=?, decided_by=?, decided_at=?, overridden=?, "
                   "officer_reason=? WHERE id=? AND final_decision IS NULL RETURNING id",
                   decision, final, name, db.now(), override, reason, row)
    if saved:
        db.log(row, name, "overridden" if override else "accepted", decision=decision, amount=final, reason=reason,
               recommended=result["decision"], recommended_amount=result["payable_amount"])
        pushes.queue_push(row)
    return back_to(row, "Decision saved. It is being sent to the core system.")


@router.post("/claims/{row}/reconcile")
def check_core(row: int, name: str = Depends(officer)):
    db.run("UPDATE pushes SET status='sent' WHERE claim=? AND status IN ('confirmed','mismatch')", row)
    db.log(row, name, "core_check_requested")
    return back_to(row, "Checking with the core system. Refresh in a few seconds.")
