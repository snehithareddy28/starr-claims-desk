# Starr Claims Copilot

Helps health insurance officers decide claims faster. It reads the scanned documents, applies the policy rules, looks for signs of fraud and shows the officer an amount with a reason on every line. The officer decides, and the decision goes to Starr Health's core system.

Built for India AI Open, Round 2 (Forward Deployed Engineer, Scale) by Snehitha.

- **Live link:** https://starr-claims.tail2e2a5a.ts.net (runs on a laptop, so it is only up while that laptop is on)
- **Test logins:** `asha` or `ravi`, both with the password `claims-d6e40b` (demo data only)
- **Demo video:** [docs/demo.mp4](docs/demo.mp4) (52 seconds, captions, no sound)
- **More:** [Architecture](ARCHITECTURE.md) · [Rollout plan](docs/ROLLOUT.md) · [Changelog](CHANGELOG.md)

## Try it

1. Log in and choose **New claim**.
2. Upload one of the sample PDFs from [app/static/samples](app/static/samples). For `CR2.pdf`, use claim ID `DEMO-CR2`, policy `STH2403219` and set the network to **No**. With any other claim ID it is flagged as a duplicate, because `DEMO-CR2` already used that bill.
3. When it is ready, select any value to see where it was read on the scan.
4. Accept the recommendation, or override it with a reason. The page then shows the core system's reference.

## Feature status

| Part | Status | Where |
|---|---|---|
| M1 Discovery, architecture, rollout | Done | [ROLLOUT.md](docs/ROLLOUT.md), [ARCHITECTURE.md](ARCHITECTURE.md) |
| M2 Reading: upload, page sorting, fields, queue, retries, progress | Done | `app/extract.py`, `app/worker.py` |
| M3 Amounts: fixed rules, plus an LLM that explains clauses with checked quotes | Done | `app/rules.py`, `app/clauses.py` |
| M4 Fraud signals: four checks | Done | `app/fraud.py` |
| M5 Officer workbench | Done | `app/workbench.py` |
| M6 SOAP adapter: sessions, retries, request ids, status check | Done | `app/soap.py`, `app/pushes.py` |
| M7 2027 rules: day care and non-network co-pay | Done | `app/rules.py`, [CHANGELOG.md](CHANGELOG.md) |
| G1 Evals | Done | `evals/` |
| G2 Audit trail | Done | `audit` table, shown on each claim |
| Bonus: Hindi handwriting, claim chat, Docker Compose | Not built | |

## Results

| Measure | Result |
|---|---|
| Decision matches, 20 gold claims | 20 of 20 |
| Exact amount, 20 gold claims | 20 of 20 |
| Field F1 (name, dates, diagnosis, total) | 0.99 |
| 2027 change-request cases, **before** the change | 2 of 8 |
| 2027 change-request cases, **after** the change | 8 of 8 |
| All 60 sample claims | All processed; 7 sent to an officer, each with a fraud flag |
| Reading a real scanned claim (4 to 5 files) | About 20 seconds, median of 60, on a busy laptop. The slowest took 107 |
| Policy lookup in the core system | About 4 seconds more, median of 12 sample claims |
| LLM explanation, written after the result is ready | About 4 seconds and ₹0.02 a claim, 12 sample claims |

**Read these with care.** We checked the rules against the same 20 gold claims while building, so new claims may score lower. The one field miss is CLM016's discharge date: its documents print a date before admission, which the app flags as impossible.

To repeat them, with the claims pack in a folder of your choice:

```
python -m evals.run PACK_FOLDER
python -m evals.cases_2027
```

The first run reads every scan, which takes several minutes. Later runs reuse the saved text.

## Set up

Needs Python 3.12 and about 1 GB of free memory.

```
python -m venv .venv
.venv/Scripts/activate            # Linux or Mac: source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env
python -m app.policies PACK_FOLDER/policies
pytest
uvicorn app.main:app --port 9000 --env-file .env
```

`app.policies` loads the clause text from the policy PDFs, which are not in this repo. `OPENAI_API_KEY` is optional: without it, only the plain-language explanations are missing.

The live link runs on a Windows laptop: `deploy/run_windows.ps1` keeps the app running and Tailscale Funnel gives it a public HTTPS address.

For a server, `deploy/setup.sh` sets up a fresh Ubuntu 24.04 machine with HTTPS and automatic restarts. We wrote it for a cloud server but have not run it on one yet.

## Test hook

On when `EVAL_HOOK=1`.

```
POST /api/eval/claims   {"claim_id", "policy_number", "files": ["<url>"], "network": true}
                     -> {"status_url"}
GET  <status_url>    -> {"status": "queued|processing|ready|failed", "result": {...}}
```

To test with files on your own machine, also set `ALLOW_PRIVATE_URLS=1`. Never set it on a live server.

## Assumptions

- **Approve or partial:** a claim is "approve" when at least 95% of the bill is payable. The gold answers approve claims at 98% and call one at 91% partial.
- **Fraud flags** send a claim to an officer (`query`) and still show the amount, as the gold answers do.
- **Duplicate bills:** a bill belongs to the first claim that used it. Later claims with another ID are flagged; sending the first claim again is not.
- **Day care before 2027:** `claim_type` is always `inpatient` for earlier admissions, because the type did not exist.
- **Sum insured:** the core system does not say how much was already used this year, so the full amount is the limit.

## AI usage log

| What | How AI was used |
|---|---|
| Code, tests and documents | Written by Claude Code (Claude Opus 5.6), directed by Snehitha, who chose the approach, hosting and LLM |
| Checking | Claude Code ran the tests, the evals and the live SOAP service. Expected amounts for the 2027 cases were worked out by hand from the policy text, also by Claude Code |
| Earlier prototype | A first version made with AI help was set aside. This repo was started again from the brief, and none of that code was copied |
| Inside the product | OpenAI `gpt-6-luna` explains policy clauses. RapidOCR, an open-source model, reads the scans |
