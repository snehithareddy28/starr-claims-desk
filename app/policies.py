"""Policy wording, split into numbered clauses, so every citation shows the real text.

The PDFs are not in the repo. Load them once:  python -m app.policies FOLDER_WITH_PDFS
"""
import json
import re
import sys
from pathlib import Path

from app import db


def saved():
    return db.DATA / "policies.json"


def split_clauses(text):
    """'3.1 Initial waiting ... 3.2 Specific ...' -> {'3.1': 'Initial waiting ...', ...}"""
    text = " ".join(text.split())
    parts = re.split(r"(?<!\S)([1-7]\.[1-9]) (?=[A-Z])", text)
    clauses = {}
    for number, body in zip(parts[1::2], parts[2::2]):
        clauses[number] = re.sub(r"\s+[1-7]\. (Definitions|Coverage|Waiting periods|Limits|Exclusions|Cost sharing|Claims)$",
                                 "", body).strip()
    return clauses


def load():
    return json.loads(saved().read_text(encoding="utf-8")) if saved().exists() else {}


def clause_text(plan, clause):
    if clause == "CR-2027.2":
        return "Change request, admissions from 1 January 2027: a 15% co-pay applies at a non-network hospital, " \
               "added to any age co-pay, never above 30% in total."
    return load().get(plan, {}).get(clause)


if __name__ == "__main__":
    import pymupdf
    result = {}
    for plan in ("smart", "family", "senior"):
        with pymupdf.open(next(Path(sys.argv[1]).glob(f"{plan}*.pdf"))) as doc:
            result[plan.upper()] = split_clauses(" ".join(page.get_text() for page in doc))
    db.DATA.mkdir(parents=True, exist_ok=True)
    saved().write_text(json.dumps(result, indent=1), encoding="utf-8")
    print({plan: sorted(c) for plan, c in result.items()})
