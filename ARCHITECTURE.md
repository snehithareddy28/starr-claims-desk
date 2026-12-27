# Architecture

One Python app, one background worker, one SQLite file. Small on purpose: it is easy to follow, and easy to split later.

```mermaid
flowchart LR
  U[Officer upload] --> Q[(Queue: claims table)]
  H[Test hook] --> Q
  Q --> R[Read pages<br>OCR on our server]
  R --> X[Fields, each with<br>its page and box]
  C[Core system<br>SOAP] -- policy details --> A
  X --> F[Fraud checks] --> A[Rules engine<br>amount and reasons]
  A --> W[Officer workbench]
  A -. after the amount is saved .-> L[LLM explains clauses<br>quotes checked]
  L --> W
  W -- decision --> P[Push with a request id] --> C
  C -- status --> P
```

## What happens to a claim

1. **Arrive.** The hook or an upload saves the claim as `queued` and answers at once.
2. **Read** (`extract.py`). The worker takes the oldest claim, turns each page into text with positions, sorts the pages by type and finds the fields. Meanwhile it asks the core system for the policy.
3. **Check** (`fraud.py`). Four checks: duplicate bill, impossible dates, wrong total, name or age mismatch.
4. **Work out the amount** (`rules.py`). Plain arithmetic. Every line gets a payable amount, a reason and a clause.
5. **Explain** (`clauses.py`). Once the result is saved, an LLM explains the clauses with quotes. It cannot change the result.
6. **Decide** (`workbench.py`). An officer accepts, or overrides with a reason.
7. **Send** (`pushes.py`, `soap.py`). The decision goes to the core system, then we ask for the status and compare it with ours.

## Data model

| Table | Holds |
|---|---|
| `claims` | One row per submission: status, progress, fields, policy details, result, final decision. Also the queue. |
| `files` | The files of each claim |
| `bills` | Fingerprints of each bill, to find duplicates across claims |
| `hospitals` | Network status, as set by officers |
| `pushes` | One row per decision sent, with its request id and the core system's reference |
| `audit` | Every automated and human step. The database refuses to change or delete rows. |

## Choices and what they cost

| Choice | Why | Cost |
|---|---|---|
| Amount, decision and flags come from code, not an LLM | The same claim always gives the same amount, and every rupee can be explained | New rules need a code change |
| OCR on our own server | Scans never leave it, and there is no fee per page | Slower than a cloud service, and handwriting is less reliable |
| Rules chosen by admission date | Queued claims keep the terms they were admitted under | Old rule sets stay in the code |
| One claim at a time | OCR is heavy, and duplicates are found in arrival order | A burst of claims waits in line |
| SQLite as database and queue | Nothing else to run, and claims survive a restart | One server only |
| Anything uncertain goes to an officer | A wrong payment costs more than a question | More work for officers when scans are poor |

## When things fail

| Failure | What happens |
|---|---|
| The server restarts during a claim | The claim goes back in the queue |
| Reading or the core system fails | Up to 3 tries with a wait between them, then `failed` with the reason and a "Try again" button |
| A file is damaged or not a PDF, JPG or PNG | It fails at once, because trying again would not help |
| The core session expires | Log in again and repeat the call |
| The core is busy or down when sending a decision | The decision is kept and sent later with the same request id, so it is recorded only once |
| The LLM fails | The claim is unaffected; the page says that the explanation is not available |

## Security

- File links are checked at every redirect and may not point to private addresses. Files are limited to 25 MB and recognised by content, not by name.
- Officer pages need a login, and forms sent from other sites are refused.
- The test hook has no login, because the contest requires that. It is off unless `EVAL_HOOK=1`.
- **Before real use:** single sign-on in place of the shared test passwords, encrypted storage, a rule for how long scans are kept, and closing a small gap where a link's address could change between our check and the download.
