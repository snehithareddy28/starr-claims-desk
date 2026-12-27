import pytest

from app.soap import CoreSystem, SoapError


class FakeCore:
    """Answers with whatever we line up, and remembers what was asked."""
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, operation, fields):
        self.calls.append((operation, fields))
        if operation == "Login":
            return {"SessionToken": f"token{len(self.calls)}"}
        reply = self.replies.pop(0) if self.replies else {"Status": "OK"}
        if isinstance(reply, str):
            raise SoapError(reply)
        return reply


def names(fake):
    return [operation for operation, _ in fake.calls]


def test_one_login_is_shared():
    fake = FakeCore()
    core = CoreSystem(fake, sleep=lambda s: None)
    core.get_status("A"), core.get_status("B")
    assert names(fake) == ["Login", "GetClaimStatus", "GetClaimStatus"]


def test_logs_in_again_when_the_session_expires():
    fake = FakeCore("SESSION_EXPIRED")
    CoreSystem(fake, sleep=lambda s: None).get_status("A")
    assert names(fake) == ["Login", "GetClaimStatus", "Login", "GetClaimStatus"]


def test_logs_in_again_before_the_25_call_limit():
    fake = FakeCore()
    core = CoreSystem(fake, sleep=lambda s: None)
    for _ in range(25):
        core.get_status("A")
    assert names(fake).count("Login") == 2


def test_busy_waits_longer_and_repeats_the_same_request_id():
    waits, fake = [], FakeCore("SYSTEM_BUSY", "UNREACHABLE")
    CoreSystem(fake, sleep=waits.append).submit_decision("A", "approve", 10, "ok", "req-1")
    assert waits == [1, 2]
    assert [f["RequestId"] for op, f in fake.calls if op == "SubmitClaimDecision"] == ["req-1"] * 3


def test_unknown_policy_is_not_retried():
    fake = FakeCore("POLICY_NOT_FOUND")
    with pytest.raises(SoapError, match="POLICY_NOT_FOUND"):
        CoreSystem(fake, sleep=lambda s: None).get_policy("X")
    assert names(fake) == ["Login", "GetPolicy"]
