"""Fetch each member once from the SOAP service and keep them, so evals can be repeated."""
import json
import sys
from pathlib import Path

from app.soap import core

SAVED = Path("data/members.json")


def load_members(pack):
    members = json.loads(SAVED.read_text()) if SAVED.exists() else {}
    for claim in json.loads((Path(pack) / "claims_index.json").read_text()):
        if claim["policy_number"] not in members:
            members[claim["policy_number"]] = core.get_policy(claim["policy_number"])
            SAVED.parent.mkdir(exist_ok=True)
            SAVED.write_text(json.dumps(members, indent=1))
            print(claim["policy_number"], "fetched", flush=True)
    return members


if __name__ == "__main__":
    load_members(sys.argv[1])
