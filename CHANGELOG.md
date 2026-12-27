# Changelog

## 27 December 2026: rules for admissions from 1 January 2027

**What changed**

- **Day care claims.** A claim is day care when the discharge summary says "day care" or "day-care", or when admission and discharge are on the same date. The room rent limit and the proportionate deduction no longer apply to it. Non-payable items, waiting periods, the cataract sub-limit and co-pay still do.
- **Non-network co-pay of 15%.** It is taken after all other deductions and added to any age or plan co-pay. The total is never above 30%.
- The test hook returns `claim_type`: `inpatient` or `daycare`. Nothing else in the hook changed.
- The workbench shows the claim type, and officers can set a hospital's network status when it is unknown. The app remembers it for that hospital's next claim.

**Why**

Starr Health changed its policy terms for admissions on or after 1 January 2027. Earlier admissions keep the old terms.

**How it is kept safe**

The rule set is chosen by the admission date, not by today's date, so claims already in the queue are not affected. The rules are in `app/rules.py`, with tests on both sides of the cut-off in `tests/test_rules.py`.

**Effect:** 2 of 8 change-request cases were right before, 8 of 8 after. The 20 gold claims, all from 2026, gave the same results before and after.
