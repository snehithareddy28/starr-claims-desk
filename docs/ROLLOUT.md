# Discovery and rollout plan

For Starr Health's claims, IT and compliance leads.

## The problem

Starr Health handles 40,000 claims a month. An officer reads 10 to 40 pages for each one, applies the policy, looks for fraud and decides. It takes 4 days.

Most of that time goes on finding facts in scans and doing the same arithmetic again. The copilot does both and shows its work. The officer still makes every decision.

## What we would confirm in the first week

| Question | Who can answer | Why it matters |
|---|---|---|
| How are the 4 days split between waiting and working? | Claims operations | If most of it is waiting, faster reading alone will not fix it |
| When does an officer approve a claim with small deductions, rather than mark it partial? | Senior officers | We assumed 95% of the bill, based on the sample answers |
| What is in Annexure II (day care procedures)? | Policy team | It was not in the documents we received |
| Is there a master list of network hospitals? | Provider team | Officers set this by hand today |
| How much sum insured has a member already used this year? | Core system owner | The core system gives the full sum insured, not what is left |
| Who may override, and up to what amount? | Claims head | Large overrides may need a second person |

## Pilot: 5 officers, 4 weeks

| Week | What happens | Move on when |
|---|---|---|
| 1. Shadow | Officers work as usual. The copilot runs on the same claims and nobody acts on it. | Amounts match the officers on 90% of claims, and every mismatch is explained |
| 2. Assist | The 5 officers use it on simple claims: one bill, no fraud signals. | No wrong payment gets past an officer |
| 3. Widen | All claim types, including fraud signals. | Overrides are under 15% |
| 4. Decide | Compare with a similar group of officers who did not use it. | The measures below are met |

After that: 25 officers, then everyone, one office at a time. The old process stays available throughout. Turning the copilot off loses nothing, because decisions are already in the core system.

## How we would measure success

| Measure | Today | Pilot target |
|---|---|---|
| Time from receipt to decision | 4 days | Under 1 day |
| Officer time per claim | Measure in week 1 | Half |
| Amount matches a senior officer's review | Measure in week 1 | 98% |
| Overrides | None yet | Under 15%, each with a reason |
| Fraud signals that officers agree with | None yet | Over 70% |

The workbench already shows the turnaround and override figures.

## Risks

| Risk | What we do about it |
|---|---|
| A scan is misread | Every value links to its place on the page. Missing or conflicting values go to an officer. |
| Officers accept without looking | Claims with a question have no accept button. During the pilot, a senior officer rechecks 5% of accepted claims. |
| An honest member is flagged for fraud | A flag never rejects a claim. It shows the reason and asks an officer. |
| The core system is slow or down | Calls are retried, and decisions wait safely until they are sent. The same decision cannot be submitted twice. |
| Rules change again | Each rule set belongs to a range of admission dates and is tested on both sides of the cut-off. |
| The AI writes something wrong | It only explains clauses. It cannot change an amount, a decision or a flag, and quotes that are not in the policy are removed. |

## Where the data goes

| Data | Where it is handled |
|---|---|
| Scans, extracted fields, decisions, audit log | On one machine: today a laptop in India. Production must run in an India cloud region. |
| Reading the scans (OCR) | On that same server. No page image is sent to another company. |
| Policy clauses, diagnosis, bill items and amounts | Sent to OpenAI to write the explanations. Names, policy numbers and scans are not sent. |
| Decisions | Sent to Starr Health's core system. |

**The gap to close before real claims:** this demo uses a standard OpenAI account, so the text sent for explanations may be handled outside India. A diagnosis is health data even without a name. OpenAI's documentation says approved organisations can have this model run in India ([data residency guide](https://developers.openai.com/api/docs/guides/data-residency)), and the app needs only one setting changed to use it. Until Starr Health has that approval, leave the OpenAI key empty: everything except the plain-language explanations still works.

## Scale

40,000 claims a month is about 1,800 each working day. The demo reads one claim at a time on one small server, which is enough for a pilot but not for full volume. Full volume needs several reading servers sharing one queue, and a managed database in place of SQLite. Finding duplicate bills must then lock on the bill number, so two copies read at the same moment are still caught.
