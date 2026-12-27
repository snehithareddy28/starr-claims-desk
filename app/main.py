"""The web app. This file holds the test hook and /health; the officer pages are in workbench.py."""
import json
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from app import db, worker
from app.download import name_from


@asynccontextmanager
async def lifespan(_app):
    db.setup()
    if os.getenv("RUN_WORKER", "1") == "1":
        worker.start()
    yield


app = FastAPI(title="Starr Claims Copilot", lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get("/health")
def health():
    waiting = db.run("SELECT COUNT(*) AS n FROM claims WHERE status IN ('queued','processing')")[0]["n"]
    return {"ok": True, "waiting": waiting}


class HookClaim(BaseModel):
    claim_id: str = Field(min_length=1, max_length=100)
    policy_number: str = Field(min_length=1, max_length=100)
    files: list[str] = Field(min_length=1, max_length=40)
    network: bool | None = None


def hook_enabled():
    if os.getenv("EVAL_HOOK") != "1":
        raise HTTPException(404)


@app.post("/api/eval/claims")
def hook_submit(claim: HookClaim, request: Request):
    hook_enabled()
    files = [{"name": name_from(url, n), "url": url} for n, url in enumerate(claim.files, 1)]
    row = db.add_claim(claim.claim_id, claim.policy_number, claim.network, "hook", files, "test hook")
    base = os.getenv("PUBLIC_URL") or str(request.base_url)
    return {"status_url": f"{base.rstrip('/')}/api/eval/claims/{row}"}


@app.get("/api/eval/claims/{row}")
def hook_status(row: int):
    hook_enabled()
    claim = db.get_claim(row)
    if not claim or claim["source"] != "hook":
        raise HTTPException(404)
    if claim["status"] != "ready":
        return {"status": claim["status"]}
    r = json.loads(claim["result"])
    return {"status": "ready", "result": {
        "decision": r["decision"], "payable_amount": r["payable_amount"], "claim_type": r["claim_type"],
        "fields": r["fields"], "fraud_flags": list(r["fraud_flags"])}}
