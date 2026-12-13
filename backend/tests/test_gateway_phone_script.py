"""The phone script (gateway_phone/gateway.py), run here with Termux replaced by a stub."""
import asyncio
import importlib.util
import os
from pathlib import Path

import pytest

from app import gateway
from app import settings as S

os.environ["HAVEN_FAKE_TERMUX"] = "1"
spec = importlib.util.spec_from_file_location(
    "phone_gateway", Path(__file__).resolve().parents[2] / "gateway_phone" / "gateway.py")
phone = importlib.util.module_from_spec(spec)
spec.loader.exec_module(phone)


def test_phone_and_backend_agree_on_the_hello_proof(monkeypatch):
    monkeypatch.setattr(S, "GATEWAY_TOKEN", "shared-secret")
    nonce = "cd" * 16
    assert phone.expected_sig("shared-secret", nonce, "192.168.1.5", 8000) == \
        gateway.hello_signature(nonce, "192.168.1.5", 8000)
    # Bound to the address: a proof for another address does not match.
    assert phone.expected_sig("shared-secret", nonce, "192.168.1.66", 8000) != \
        gateway.hello_signature(nonce, "192.168.1.5", 8000)


@pytest.mark.parametrize("msg,result", [
    ({"action": "sms", "to": "+919876543210", "text": "SOS from Riya"}, "ok"),
    ({"action": "call", "to": "+919876543210"}, "ok"),
    ({"action": "sms", "to": "+14155550100", "text": "x"}, "error: bad number"),
    ({"action": "call", "to": "112"}, "error: bad number"),
    ({"action": "sms", "to": "+919876543210", "text": ""}, "error: bad text"),
    ({"action": "sms", "to": "+919876543210", "text": "x" * 481}, "error: bad text"),
    ({"action": "shell", "to": "+919876543210"}, "error: unknown action"),
])
def test_phone_only_runs_valid_jobs(msg, result):
    assert phone.FAKE
    assert asyncio.run(phone.do_job(msg)) == result


def test_phone_masks_numbers_in_its_log():
    assert phone.mask("+919876543210") == "+91******3210"
