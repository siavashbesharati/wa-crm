import unittest

from app.models import Lead
from app.services.channel_labels import (
    channel_label_fa,
    format_channel_awareness_for_prompt,
    normalize_channel_slug,
    resolve_lead_channel_slug,
)


class ChannelLabelsTests(unittest.TestCase):
    def test_normalize_connector_aliases(self) -> None:
        self.assertEqual(normalize_channel_slug("divar_api"), "divar")
        self.assertEqual(normalize_channel_slug("baileys"), "whatsapp")

    def test_label_known_and_unknown(self) -> None:
        self.assertEqual(channel_label_fa("divar"), "دیوار")
        self.assertEqual(channel_label_fa("telegram"), "تلگرام")
        self.assertEqual(channel_label_fa("new_social"), "new social")

    def test_resolve_from_lead(self) -> None:
        lead = Lead(source_channel="bale", phone="")
        self.assertEqual(resolve_lead_channel_slug(lead), "bale")

    def test_awareness_includes_channel(self) -> None:
        lead = Lead(source_channel="divar", name="آگهی تست", phone="")
        block = format_channel_awareness_for_prompt(lead)
        self.assertIn("دیوار", block)
        self.assertIn("divar", block)
        self.assertIn("شماره موبایل", block)


if __name__ == "__main__":
    unittest.main()