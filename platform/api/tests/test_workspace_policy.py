"""A workspace may narrow the organization's send rules, never widen them."""

import unittest

from app.models import AiPersona, AiPolicy
from app.services.persona import WorkspaceGate, effective_policy


def org_policy(**kw):
    p = AiPolicy(id="policy-1", org_id="org-1")
    p.auto_send_enabled = kw.get("auto_send_enabled", True)
    p.business_hours_only = kw.get("business_hours_only", False)
    p.hours_start = kw.get("hours_start", "09:00")
    p.hours_end = kw.get("hours_end", "18:00")
    p.min_confidence = kw.get("min_confidence", 0.45)
    p.allowed_stages = kw.get("allowed_stages", ["new", "follow_up", "won"])
    p.fallback_message = kw.get("fallback_message", "org fallback")
    p.auto_apply_stage = kw.get("auto_apply_stage", True)
    return p


def workspace(**kw):
    p = AiPersona(id="ws-1", org_id="org-1", name="clinic")
    for field in (
        "auto_send_mode",
        "business_hours_mode",
        "hours_start",
        "hours_end",
        "allowed_stages_json",
        "fallback_message",
    ):
        setattr(p, field, kw.get(field, ""))
    p.min_confidence_override = kw.get("min_confidence_override", -1)
    return p


class TestEffectivePolicy(unittest.TestCase):
    def test_no_workspace_hands_back_the_org_object_itself(self):
        policy = org_policy()
        self.assertIs(effective_policy(policy, None), policy)

    def test_an_untouched_workspace_hands_back_the_org_object_itself(self):
        policy = org_policy()
        self.assertIs(effective_policy(policy, workspace()), policy)

    def test_a_workspace_cannot_turn_itself_on_when_the_org_is_off(self):
        gate = effective_policy(org_policy(auto_send_enabled=False), workspace(auto_send_mode="on"))
        self.assertFalse(gate.auto_send_enabled)

    def test_a_workspace_can_mute_its_own_numbers(self):
        gate = effective_policy(org_policy(), workspace(auto_send_mode="off"))
        self.assertFalse(gate.auto_send_enabled)

    def test_a_workspace_cannot_widen_hours_the_org_is_restricting(self):
        gate = effective_policy(
            org_policy(business_hours_only=True, hours_start="09:00", hours_end="18:00"),
            workspace(business_hours_mode="off", hours_start="00:00", hours_end="23:59"),
        )
        self.assertTrue(gate.business_hours_only)
        self.assertEqual((gate.hours_start, gate.hours_end), ("09:00", "18:00"))

    def test_hours_written_without_switching_the_mode_on_are_ignored(self):
        policy = org_policy()
        self.assertIs(effective_policy(policy, workspace(hours_start="00:00", hours_end="23:59")), policy)

    def test_a_workspace_can_restrict_hours_the_org_leaves_open(self):
        gate = effective_policy(org_policy(), workspace(business_hours_mode="on", hours_start="12:00", hours_end="18:00"))
        self.assertTrue(gate.business_hours_only)
        self.assertEqual((gate.hours_start, gate.hours_end), ("12:00", "18:00"))

    def test_confidence_only_ever_goes_up(self):
        looser = effective_policy(org_policy(min_confidence=0.55), workspace(min_confidence_override=0.3))
        self.assertAlmostEqual(looser.min_confidence, 0.55)
        tighter = effective_policy(org_policy(min_confidence=0.55), workspace(min_confidence_override=0.8))
        self.assertAlmostEqual(tighter.min_confidence, 0.8)

    def test_stages_are_intersection_in_the_org_order(self):
        gate = effective_policy(
            org_policy(allowed_stages=["new", "follow_up", "won"]),
            workspace(allowed_stages_json='["won", "new", "refunded"]'),
        )
        self.assertEqual(gate.allowed_stages, ["new", "won"])

    def test_a_broken_stage_list_inherits_instead_of_silencing_the_workspace(self):
        gate = effective_policy(org_policy(), workspace(allowed_stages_json="not json"))
        self.assertEqual(gate.allowed_stages, ["new", "follow_up", "won"])

    def test_an_empty_stage_list_means_nothing_is_answerable(self):
        gate = effective_policy(org_policy(), workspace(allowed_stages_json="[]"))
        self.assertEqual(gate.allowed_stages, [])

    def test_fallback_text_prefers_the_workspace(self):
        gate = effective_policy(org_policy(), workspace(fallback_message="clinic fallback"))
        self.assertEqual(gate.fallback_message, "clinic fallback")
        self.assertEqual(effective_policy(org_policy(), workspace()).fallback_message, "org fallback")

    def test_org_only_fields_are_passed_through_untouched(self):
        gate = effective_policy(org_policy(auto_apply_stage=False), workspace(auto_send_mode="off"))
        self.assertFalse(gate.auto_apply_stage)

    def test_the_gate_is_not_an_ai_policy(self):
        gate = effective_policy(org_policy(), workspace(auto_send_mode="off"))
        self.assertIsInstance(gate, WorkspaceGate)
        for org_only in ("llm_settings", "provider_mode", "payment_guidance", "group_reply_mode"):
            self.assertFalse(hasattr(gate, org_only))

    def test_missing_org_policy_stays_missing(self):
        self.assertIsNone(effective_policy(None, workspace(auto_send_mode="off")))

    def test_a_null_column_inherits_rather_than_crashing(self):
        p = workspace(auto_send_mode="off")
        p.min_confidence_override = None
        self.assertFalse(effective_policy(org_policy(), p).auto_send_enabled)


if __name__ == "__main__":
    unittest.main()
