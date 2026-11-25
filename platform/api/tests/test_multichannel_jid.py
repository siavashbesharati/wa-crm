"""Outbound JID must follow the sending account channel, not stale lead fields."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.services.wa_jid import resolve_target_jid


def _lead(**kwargs):
    defaults = dict(
        source_channel="divar",
        chat_type="pv",
        external_chat_id="bale:user:381966434",
        phone="09195410188",
        name="علی",
        wa_lid="",
    )
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _link(ext: str):
    return SimpleNamespace(external_chat_id=ext)


class TestMultichannelJid(unittest.TestCase):
    def test_divar_account_uses_divar_uuid_on_link(self):
        lead = _lead()
        divar_id = "cf3a3890-c597-4986-883f-b279dd718e4a"
        self.assertEqual(
            resolve_target_jid(lead, _link(divar_id), account_channel="divar"),
            divar_id,
        )

    def test_bale_account_uses_bale_key_on_link(self):
        lead = _lead()
        self.assertEqual(
            resolve_target_jid(
                lead, _link("bale:user:381966434"), account_channel="bale"
            ),
            "bale:user:381966434",
        )

    def test_divar_ignores_wa_jid_on_lead_row(self):
        lead = _lead(
            source_channel="divar",
            external_chat_id="09195410188@s.whatsapp.net",
            phone="09195410188",
        )
        divar_id = "cf3a3890-c597-4986-883f-b279dd718e4a"
        self.assertEqual(
            resolve_target_jid(lead, _link(divar_id), account_channel="divar"),
            divar_id,
        )

    def test_bale_not_inferred_from_lead_when_divar_account(self):
        lead = _lead(source_channel="divar", external_chat_id="bale:user:1")
        self.assertEqual(
            resolve_target_jid(
                lead,
                _link("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
                account_channel="divar",
            ),
            "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        )


if __name__ == "__main__":
    unittest.main()