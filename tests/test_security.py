import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import security  # noqa: E402
from app.config import settings  # noqa: E402


class SecurityTests(unittest.TestCase):
    def setUp(self):
        settings.app_password = "pw-123"
        settings.secret_key = "unit-test-secret"

    def test_session_roundtrip(self):
        t = security.make_session()
        self.assertTrue(security.valid_session(t))

    def test_tampered_or_expired_rejected(self):
        t = security.make_session()
        exp, sig = t.split(".")
        self.assertFalse(security.valid_session(f"{int(exp) + 999}.{sig}"))
        self.assertFalse(security.valid_session(f"{int(time.time()) - 5}.{security._sig(int(time.time()) - 5)}"))
        self.assertFalse(security.valid_session(None))
        self.assertFalse(security.valid_session("garbage"))

    def test_password_check(self):
        self.assertTrue(security.password_ok("pw-123"))
        self.assertFalse(security.password_ok("pw-124"))

    def test_lockout(self):
        for _ in range(8):
            security.note_failure("1.2.3.4")
        self.assertTrue(security.locked_out("1.2.3.4"))
        self.assertFalse(security.locked_out("5.6.7.8"))


if __name__ == "__main__":
    unittest.main()
