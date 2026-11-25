import unittest
from unittest.mock import MagicMock

from app.models import Lead
from app.services.lead_identity import is_divar_peer_id


class LeadPhoneMergeTests(unittest.TestCase):
    def test_divar_uuid_detection(self) -> None:
        self.assertTrue(is_divar_peer_id("cf3a3890-c597-4986-883f-b279dd718e4a"))
        self.assertFalse(is_divar_peer_id("989121234567@s.whatsapp.net"))


if __name__ == "__main__":
    unittest.main()