import unittest

from app.models import Lead
from app.services.lead_contact_capture import (
    extract_contact_name_from_text,
    extract_phones_from_text,
    maybe_capture_lead_contact_from_inbound,
)


class LeadContactCaptureTests(unittest.TestCase):
    def test_extract_phone_from_message(self) -> None:
        self.assertEqual(extract_phones_from_text("شمارم ۰۹۱۲۱۲۳۴۵۶۷ است"), ["09121234567"])
        self.assertEqual(extract_phones_from_text("09129876543"), ["09129876543"])

    def test_extract_name_patterns(self) -> None:
        self.assertEqual(extract_contact_name_from_text("نامم علی رضایی"), "علی رضایی")
        self.assertEqual(extract_contact_name_from_text("من سارا هستم"), "سارا")

    def test_updates_divar_lead(self) -> None:
        lead = Lead(
            name="کلاس های خصوصی آنلاین برگزار کنید",
            phone="",
            source_channel="divar",
        )
        applied = maybe_capture_lead_contact_from_inbound(lead, "سلام نامم مینا هستم 09121112233")
        self.assertEqual(applied.get("phone"), "09121112233")
        self.assertEqual(applied.get("name"), "مینا")

    def test_updates_divar_lead_split(self) -> None:
        lead = Lead(name="آگهی تست", phone="", source_channel="divar")
        applied = maybe_capture_lead_contact_from_inbound(lead, "09123334455")
        self.assertEqual(applied.get("phone"), "09123334455")
        self.assertEqual(lead.phone, "09123334455")


if __name__ == "__main__":
    unittest.main()