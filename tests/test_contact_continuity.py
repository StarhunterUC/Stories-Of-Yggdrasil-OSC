import copy
import unittest

from stories_yggdrasil_osc.combat import CombatState
from stories_yggdrasil_osc.config import DEFAULT_CONFIG
from stories_yggdrasil_osc.contact_continuity import ContactContinuityGate
from stories_yggdrasil_osc.controller import BridgeController


class ContinuityModelTests(unittest.TestCase):
    def make_gate(self, sensors=("SoY_ContactPresence0",)):
        return ContactContinuityGate(sensors, clearance_seconds=0.12, cooldown_seconds=1.0)

    def test_initial_high_does_not_arm(self):
        gate = self.make_gate()
        gate.observe("SoY_ContactPresence0", True, now=1.0)
        self.assertEqual(gate.claim(now=1.1), (False, "no_verified_contact_reentry"))

    def test_clear_then_enter_once(self):
        gate = self.make_gate()
        gate.observe("SoY_ContactPresence0", False, now=1.0)
        gate.advance(now=1.121)
        gate.observe("SoY_ContactPresence0", True, now=1.3)
        self.assertEqual(gate.claim(now=1.4), (True, "candidate_only"))
        self.assertEqual(gate.claim(now=3.0), (False, "contact_still_held"))

    def test_exit_and_reentry_required(self):
        gate = self.make_gate()
        gate.observe("SoY_ContactPresence0", False, now=1)
        gate.advance(now=1.2)
        gate.observe("SoY_ContactPresence0", True, now=1.3)
        self.assertTrue(gate.claim(now=1.4)[0])
        gate.observe("SoY_ContactPresence0", False, now=2.4)
        gate.advance(now=2.6)
        gate.observe("SoY_ContactPresence0", True, now=2.7)
        self.assertTrue(gate.claim(now=2.8)[0])

    def test_glitch_not_a_release(self):
        gate = self.make_gate()
        gate.observe("SoY_ContactPresence0", False, now=0)
        gate.advance(now=0.2)
        gate.observe("SoY_ContactPresence0", True, now=1)
        self.assertTrue(gate.claim(now=1.1)[0])
        gate.observe("SoY_ContactPresence0", False, now=1.2)
        gate.advance(now=1.25)
        gate.observe("SoY_ContactPresence0", True, now=1.26)
        self.assertFalse(gate.claim(now=2.5)[0])

    def test_cooldown_denial_consumes_reentry(self):
        gate = self.make_gate()
        gate.observe("SoY_ContactPresence0", False, now=0)
        gate.advance(now=0.2)
        gate.observe("SoY_ContactPresence0", True, now=1)
        self.assertTrue(gate.claim(now=1.1)[0])
        gate.observe("SoY_ContactPresence0", False, now=1.2)
        gate.advance(now=1.35)
        gate.observe("SoY_ContactPresence0", True, now=1.4)
        self.assertEqual(gate.claim(now=1.45), (False, "local_cooldown"))
        self.assertEqual(gate.claim(now=4.0), (False, "contact_still_held"))

    def test_multiple_zones_need_all_clear(self):
        gate = self.make_gate(("SoY_ContactPresence0", "SoY_ContactPresence1"))
        gate.observe("SoY_ContactPresence0", False, now=0)
        gate.advance(now=1)
        gate.observe("SoY_ContactPresence0", True, now=1.1)
        self.assertFalse(gate.claim(now=1.2)[0])  # second sensor still unknown
        gate.observe("SoY_ContactPresence0", False, now=1.3)
        gate.observe("SoY_ContactPresence1", False, now=1.31)
        gate.advance(now=1.5)
        gate.observe("SoY_ContactPresence0", True, now=1.6)
        self.assertTrue(gate.claim(now=1.7)[0])
        gate.observe("SoY_ContactPresence1", True, now=1.8)
        gate.observe("SoY_ContactPresence0", False, now=1.9)
        gate.advance(now=2.5)
        gate.observe("SoY_ContactPresence0", True, now=2.6)
        self.assertFalse(gate.claim(now=2.7)[0])

    def test_avatar_change_clears_trust_not_physical_proof(self):
        gate = self.make_gate()
        gate.observe("SoY_ContactPresence0", False, now=0)
        gate.advance(now=1)
        gate.observe("SoY_ContactPresence0", True, now=2)
        self.assertTrue(gate.claim(now=2.1)[0])
        gate.reset()
        gate.observe("SoY_ContactPresence0", True, now=3)
        self.assertFalse(gate.claim(now=3.5)[0])

    def test_invalid_sensor_contract_fails_closed(self):
        for names in ((), ("",), ("P", "P")):
            with self.assertRaises(ValueError):
                self.make_gate(names)


class ContinuityBridgeTests(unittest.TestCase):
    def setUp(self):
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.config["sam"].update({"enabled": True, "token": "paired", "authoritative_vrc_damage": True})
        self.config["combat_authority"]["continuous_overlap"] = {
            "enabled": True,
            "sensors": ["SoY_ContactPresence0"],
            "clearance_seconds": 0.12,
            "local_cooldown_seconds": 1.0,
        }
        self.events = []
        self.state = CombatState(
            maximum_hp=1000, current_hp=1000,
            damage_values=self.config["combat"]["damage"],
            invulnerability_seconds=1,
            critical_hp_percent=0.25,
            status_rules=self.config["statuses"],
            clear_statuses_when_disabled=True,
            combat_enabled=True,
        )
        self.bridge = BridgeController(
            config=self.config, state=self.state,
            send_parameter=lambda n, v: None,
            pulse_parameter=lambda n, d: None,
            event_sink=self.events.append,
        )

    def osc(self, param, value, when):
        self.bridge.handle_osc("/avatar/parameters/" + param, (value,), now=when)

    def test_missing_sensor_holds_hit_not_legacy_fallback(self):
        self.osc("SoY_HitAverage", True, 1)
        self.bridge.tick(1.2)
        self.assertFalse(any(x.event == "hit_contact" for x in self.events))
        self.assertTrue(any(x.event == "contact_overlap_hold" for x in self.events))
        self.assertEqual(self.bridge.telemetry["hit_event"], "")

    def test_iframe_ended_but_weapon_still_inside(self):
        self.osc("SoY_ContactPresence0", False, 0)
        self.bridge.tick(0.2)
        self.osc("SoY_ContactPresence0", True, 1)
        self.osc("SoY_HitAverage", True, 1.01)
        self.bridge.tick(1.2)
        self.assertEqual(len([x for x in self.events if x.event == "hit_contact"]), 1)
        # Simulate I-frame turning off and re-enabling a damage receiver. It
        # emits another OnEnter while independent physical presence remains high.
        self.osc("SoY_HitAverage", False, 1.3)
        self.osc("SoY_HitAverage", True, 3.0)
        self.bridge.tick(3.2)
        self.assertEqual(len([x for x in self.events if x.event == "hit_contact"]), 1)
        self.assertTrue(any(x.event == "contact_overlap_hold" for x in self.events))

    def test_new_contact_after_real_exit(self):
        self.test_iframe_ended_but_weapon_still_inside()
        self.osc("SoY_ContactPresence0", False, 4.0)
        self.bridge.tick(4.2)
        self.osc("SoY_ContactPresence0", True, 4.3)
        self.osc("SoY_HitAverage", False, 4.31)
        self.osc("SoY_HitAverage", True, 4.32)
        self.bridge.tick(4.5)
        self.assertEqual(len([x for x in self.events if x.event == "hit_contact"]), 2)

    def test_avatar_change_blocks_instant_reattack(self):
        self.osc("SoY_ContactPresence0", False, 0)
        self.bridge.tick(0.2)
        self.osc("SoY_ContactPresence0", True, 1)
        self.bridge.handle_osc("/avatar/change", ("avtr_other",), now=2)
        self.osc("SoY_ContactPresence0", True, 2.1)
        self.osc("SoY_HitAverage", True, 2.2)
        self.bridge.tick(2.4)
        self.assertFalse(any(x.event == "hit_contact" for x in self.events))

    def test_old_queued_hit_cannot_claim_new_interval(self):
        self.osc("SoY_ContactPresence0", False, 0)
        self.bridge.tick(0.2)
        self.osc("SoY_ContactPresence0", True, 1)
        self.osc("SoY_HitAverage", True, 1.01)
        self.osc("SoY_ContactPresence0", False, 1.02)
        self.bridge.tick(1.04)
        self.bridge._contact_continuity.advance(now=1.2)
        self.osc("SoY_ContactPresence0", True, 1.21)
        self.bridge.tick(1.3)
        self.assertFalse(any(x.event == "hit_contact" for x in self.events))

    def test_combat_toggle_invalidates_queued_hit(self):
        self.osc("SoY_ContactPresence0", False, 0)
        self.bridge.tick(0.2)
        self.osc("SoY_ContactPresence0", True, 1)
        self.osc("SoY_HitAverage", True, 1.01)
        self.osc("SoY_CombatEnabled", False, 1.02)
        self.osc("SoY_CombatEnabled", True, 1.03)
        self.bridge.tick(1.2)
        self.osc("SoY_HitAverage", False, 1.3)
        self.osc("SoY_HitAverage", True, 2.0)
        self.bridge.tick(2.2)
        self.assertFalse(any(x.event == "hit_contact" for x in self.events))

    def test_reset_edges_drops_queued_hit(self):
        self.osc("SoY_ContactPresence0", False, 0)
        self.bridge.tick(0.2)
        self.osc("SoY_ContactPresence0", True, 1)
        self.osc("SoY_HitAverage", True, 1.01)
        self.bridge.reset_edges()
        self.bridge.tick(1.2)
        self.assertFalse(any(x.event == "hit_contact" for x in self.events))

    def test_hit_before_witness_fails_closed(self):
        self.osc("SoY_ContactPresence0", False, 0)
        self.bridge.tick(0.2)
        self.osc("SoY_HitAverage", True, 1)
        self.osc("SoY_ContactPresence0", True, 1.01)
        self.bridge.tick(1.2)
        self.assertFalse(any(x.event == "hit_contact" for x in self.events))

    def test_default_off_preserves_current_hit_path(self):
        self.config["combat_authority"]["continuous_overlap"]["enabled"] = False
        self.bridge.reconfigure(self.config)
        self.osc("SoY_HitAverage", True, 1)
        self.bridge.tick(1.2)
        self.assertTrue(any(x.event == "hit_contact" for x in self.events))


if __name__ == "__main__":
    unittest.main()
