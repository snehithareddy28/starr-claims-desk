"""The web app. This file holds the test hook and /health; the officer pages are in workbench.py."""
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from app import db, pushes, workbench, worker
from app.download import name_from


@asynccontextmanager
async def lifespan(_app):
    db.setup()
    if os.getenv("RUN_WORKER", "1") == "1":
        worker.start()
        pushes.start()
    yield


app = FastAPI(title="Starr Claims Copilot", lifespan=lifespan, docs_url=None, redoc_url=None)
# Without SESSION_SECRET a random one is used, which just logs everyone out on a restart.
app.add_middleware(SessionMiddleware, secret_key=os.getenv("SESSION_SECRET") or secrets.token_hex(32),
                   same_site="lax", https_only=os.getenv("PUBLIC_URL", "").startswith("https"), max_age=12 * 3600)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.include_router(workbench.router)


@app.exception_handler(workbench.LoginNeeded)
def go_to_login(_request, _error):
    return RedirectResponse("/login", 303)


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
