import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock
from stories_yggdrasil_osc.app import StoriesOSCApp
from stories_yggdrasil_osc.paired_ability_contacts import AbilityContactEdges, decode_contact

class ContactEdgeTests(unittest.TestCase):
    def test_exact_ids_and_no_guard_or_design_only(self):
        self.assertEqual(decode_contact("SoY_PairedSpellAttempt_101"), ("spell:101","attempt"))
        self.assertEqual(decode_contact("SoY_PairedTechnickReceipt_42"), ("technick:42","receipt"))
        for value in ("SoY_PairedSpellAttempt_152","SoY_PairedTechnickAttempt_47",
                      "SoY_PairedSpellAttempt_0101","SoY_PairedSpellAttempt_101extra",
                      "SoY_SpellType","SoY_PairedTechnickReceipt_100"):
            self.assertIsNone(decode_contact(value))
    def test_edge_reset_and_dedup(self):
        e = AbilityContactEdges()
        n = "SoY_PairedSpellAttempt_101"
        self.assertFalse(e.observe(n, True, 1, ("a",)))
        self.assertFalse(e.observe(n, False, 2, ("a",)))
        self.assertTrue(e.observe(n, True, 3, ("a",)))
        self.assertFalse(e.observe(n, True, 3.1, ("a",)))
        self.assertFalse(e.observe(n, False, 3.2, ("a",)))
        self.assertFalse(e.observe(n, True, 3.3, ("a",)))
        self.assertFalse(e.observe(n, True, 5, ("b",)))
        self.assertFalse(e.observe(n, False, 6, ("b",)))
        self.assertTrue(e.observe(n, True, 7, ("b",)))
    def test_invalid_value_does_not_arm(self):
        e = AbilityContactEdges()
        n = "SoY_PairedTechnickReceipt_42"
        self.assertFalse(e.observe(n, "false", 1, ("a",)))
        self.assertFalse(e.observe(n, True, 2, ("a",)))

class AppAbilityRoutingTests(unittest.TestCase):
    def setUp(self):
        self.app = StoriesOSCApp.__new__(StoriesOSCApp)
        self.app.controller = NS(telemetry={"avatar_npc_mode": False})
        self.app.config = {"combat_authority":{"enabled":True,"tb19_experimental_paired_contacts":True}}
        self.app.remote_state = {
            "osc_release":{"protocol":21,"handshake_revision":11},
            "mixed_npc_session":True, "combat_runtime_id":"a"*32,
            "paired_abilities":{"allowed":{"spell:101":"Fire","spell:5":"Raise","technick:42":"First Aid"}},
        }
        self.app.last_avatar_id = "avtr_a"
        self.app.sam_client_session = "session"
        self.app.avatar_compatibility = NS(supports_isolated_native_hits=True, paired_feature_ready=Mock(return_value=True))
        self.app.state = NS(is_ko=False)
        self.app._mixed_runtime_id = Mock(return_value="a"*32)
        self.app.sam_client = Mock()
        self.app._append_activity = Mock()
    def pulse(self, name, now=1):
        self.app._handle_paired_ability_parameter(name, False, now)
        self.app._handle_paired_ability_parameter(name, True, now+0.1)
    def test_exact_attempt_and_receipt(self):
        self.pulse("SoY_PairedSpellAttempt_101")
        self.pulse("SoY_PairedTechnickReceipt_42")
        self.assertEqual(self.app.sam_client.pvp_attack_attempt.call_args.args[0], "spell:101")
        self.assertEqual(self.app.sam_client.pvp_hit_receipt.call_args.args[0], "technick:42")
        self.assertEqual(self.app.sam_client.pvp_hit_receipt.call_args.kwargs, {"runtime_id":"a"*32})
    def test_guard_unlisted_and_disabled(self):
        self.pulse("SoY_PairedTechnickAttempt_47")
        self.pulse("SoY_PairedSpellAttempt_104")
        self.app.config["combat_authority"]["tb19_experimental_paired_contacts"] = False
        self.pulse("SoY_PairedSpellAttempt_101")
        self.app.sam_client.pvp_attack_attempt.assert_not_called()
    def test_ko_can_receive_revive_not_cast(self):
        self.app.state.is_ko = True
        self.pulse("SoY_PairedSpellAttempt_101")
        self.pulse("SoY_PairedSpellReceipt_5")
        self.app.sam_client.pvp_attack_attempt.assert_not_called()
        self.app.sam_client.pvp_hit_receipt.assert_called_once()
    def test_stale_runtime_and_nonpaired(self):
        n = "SoY_PairedSpellAttempt_101"
        self.app._handle_paired_ability_parameter(n, False, 1)
        self.app._mixed_runtime_id.return_value = "b"*32
        self.app._handle_paired_ability_parameter(n, True, 2)
        self.app.sam_client.pvp_attack_attempt.assert_not_called()
        self.app.remote_state.pop("paired_abilities")
        self.pulse(n,3)
        self.app.sam_client.pvp_attack_attempt.assert_not_called()

    def test_requires_fresh_feature_marker(self):
        self.app.avatar_compatibility.paired_feature_ready.return_value = False
        self.pulse("SoY_PairedSpellAttempt_101")
        self.app.sam_client.pvp_attack_attempt.assert_not_called()
