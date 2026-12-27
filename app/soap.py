"""Adapter for Starr's old core system, which speaks SOAP (XML over HTTP).

The core is slow, is sometimes busy, and logs us out after 5 minutes or 25 calls.
This file hides all of that, so the rest of the app just calls three functions:
get_policy, submit_decision and get_status.
"""
import os
import threading
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

import httpx

URL = os.getenv("SOAP_URL", "https://d1zpa9eaxy19y4.cloudfront.net/core")
NS = "http://starrhealth.example/core/v1"
SESSION_SECONDS = 270  # the core allows 300; we renew a little early
SESSION_CALLS = 24     # the core allows 25
MAX_TRIES = 6


class SoapError(Exception):
    def __init__(self, code, message=""):
        super().__init__(f"{code}: {message}")
        self.code = code


def http_post(operation, fields):
    """Send one SOAP request and return the reply as a plain dict."""
    body = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in fields.items())
    envelope = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
        f'<{operation} xmlns="{NS}">{body}</{operation}></soap:Body></soap:Envelope>'
    )
    headers = {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"{NS}/{operation}"'}
    try:
        reply = httpx.post(URL, content=envelope.encode(), headers=headers, timeout=30)
        root = ET.fromstring(reply.content)
    except (httpx.HTTPError, ET.ParseError) as error:
        raise SoapError("UNREACHABLE", str(error))
    # Drop the namespace from each tag, so "{http://...}Plan" becomes "Plan".
    values = {el.tag.split("}")[-1]: (el.text or "").strip() for el in root.iter()}
    if "Fault" in values:
        raise SoapError(values.get("ErrorCode", "UNKNOWN"), values.get("faultstring", ""))
    return values


class CoreSystem:
    def __init__(self, post=http_post, sleep=time.sleep):
        self.post, self.sleep = post, sleep  # replaced by fakes in the tests
        self.lock = threading.Lock()         # one call at a time shares one session
        self.token, self.expires, self.calls = None, 0, 0

    def _login(self):
        reply = self.post("Login", {
            "Username": os.getenv("SOAP_USERNAME", "sandbox"),
            "Password": os.getenv("SOAP_PASSWORD", "starr-sandbox"),
        })
        self.token = reply["SessionToken"]
        self.expires, self.calls = time.time() + SESSION_SECONDS, 0

    def call(self, operation, fields):
        """Call the core. Log in when needed, and wait longer after each failure."""
        with self.lock:
            for attempt in range(MAX_TRIES):
                try:
                    if not self.token or time.time() > self.expires or self.calls >= SESSION_CALLS:
                        self._login()
                    self.calls += 1
                    return self.post(operation, {"SessionToken": self.token, **fields})
                except SoapError as error:
                    if error.code == "SESSION_EXPIRED":
                        self.token = None  # the next try logs in again
                    elif error.code not in ("SYSTEM_BUSY", "UNREACHABLE"):
                        raise              # e.g. POLICY_NOT_FOUND: trying again won't help
                    if attempt == MAX_TRIES - 1:
                        raise
                    if error.code != "SESSION_EXPIRED":
                        self.sleep(min(2 ** attempt, 10))

    def get_policy(self, policy_number):
        p = self.call("GetPolicy", {"PolicyNumber": policy_number})
        return {
            "plan": p["Plan"].upper(), "name": p["MemberName"], "age": int(p["Age"]),
            "dob": p["DateOfBirth"], "sum_insured": int(float(p["SumInsured"])),
            "start_date": p["FirstPolicyStartDate"],
        }

    def submit_decision(self, claim_id, decision, amount, remarks, request_id):
        """Safe to repeat: the core returns the first result for a request_id it has seen."""
        return self.call("SubmitClaimDecision", {
            "ClaimId": claim_id, "Decision": decision.upper(), "PayableAmount": amount,
            "Remarks": remarks, "RequestId": request_id,
        })

    def get_status(self, claim_id):
        return self.call("GetClaimStatus", {"ClaimId": claim_id})


core = CoreSystem()
