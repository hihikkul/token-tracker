"""Adding bundled roots must preserve Python's verification policy."""
import ssl
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracker import tls


class TlsContext(unittest.TestCase):
    def test_default_verification_is_preserved(self):
        ctx = tls.context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(ctx.verify_flags, ssl.create_default_context().verify_flags)


if __name__ == "__main__":
    unittest.main()
