"""Score the pipeline on the 20 gold claims. Repeatable: python -m evals.run PACK_FOLDER

Claims run in order, as they would arrive, so duplicate bills are found the same way.
"""
import json
import sys
from pathlib import Path

from app.extract import extract
from app.fraud import bill_keys, same_letters
from app.pipeline import assess
from evals.members import load_members
from evals.ocr_pack import CACHE, pages_for

FIELDS = ["patient_name", "admission_date", "discharge_date", "diagnosis", "total_billed"]


def run_pack(pack, only_cached=False):
    index = json.loads((Path(pack) / "claims_index.json").read_text())
    members, used, results = load_members(pack), {}, {}
    for claim in index:
        claim_id = claim["claim_id"]
        if only_cached and not (CACHE / f"{claim_id}.json").exists():
            continue
        pages, seconds = pages_for(pack, claim_id, claim["files"])
        extraction = extract(pages)
        keys = bill_keys(extraction)
        duplicates = sorted({used[k] for k in keys if k in used})
        for k in keys:
            used.setdefault(k, claim_id)
        results[claim_id] = {**assess(extraction, members[claim["policy_number"]], None, duplicates),
                             "ocr_seconds": seconds}
    return results


def score(results, gold):
    right = found = wanted = 0
    decisions, exact, errors, misses = 0, 0, [], []
    for g in gold:
        r = results[g["claim_id"]]
        for f in FIELDS:
            got, want = r["fields"][f], g[f]
            same = same_letters(str(got)) == same_letters(str(want))
            right, found, wanted = right + same, found + (got is not None), wanted + 1
            if not same:
                misses.append(f"{g['claim_id']} {f}: got {got!r}, gold {want!r}")
        error = abs(r["payable_amount"] - g["payable_amount"])
        errors.append(error)
        exact += error == 0
        decisions += r["decision"] == g["decision"]
        if error or r["decision"] != g["decision"]:
            misses.append(f"{g['claim_id']} got {r['decision']} {r['payable_amount']}, "
                          f"gold {g['decision']} {g['payable_amount']} | {r['reason']}")
    precision, recall = right / max(found, 1), right / max(wanted, 1)
    return {"claims": len(gold), "field_f1": round(2 * precision * recall / max(precision + recall, 1e-9), 3),
            "decision_accuracy": decisions / len(gold), "exact_amounts": exact / len(gold),
            "mean_amount_error": sum(errors) / len(errors), "misses": misses}


if __name__ == "__main__":
    pack = sys.argv[1]
    results = run_pack(pack, "--cached" in sys.argv)
    gold = [g for g in json.loads((Path(pack) / "gold_set_20.json").read_text()) if g["claim_id"] in results]
    print(json.dumps(score(results, gold), indent=1, ensure_ascii=False))
    if "--all" in sys.argv:
        for claim_id, r in results.items():
            print(claim_id, r["decision"], r["payable_amount"], r["total_billed"], r["claim_type"],
                  list(r["fraud_flags"]), r["reason"])
