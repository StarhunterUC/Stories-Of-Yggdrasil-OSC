import unittest
from stories_yggdrasil_osc.session_authority import SessionAuthority

class SessionAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.state = {"osc_release": {"protocol": 21, "handshake_revision": 11},
                      "mixed_npc_session": True, "combat_runtime_id": "a"*32,
                      "paired_abilities": {"allowed": {"spell:101":"Fire", "spell:999":"bad"},
                                          "local_guard_ids":[12, True, "13"], "helpful_item_ids":[1,8]}}
    def test_revision_and_runtime(self):
        s = SessionAuthority.from_state(self.state)
        self.assertTrue(s.mixed_transport_ready)
        self.assertEqual(s.allowed, {"spell:101"})
        self.assertEqual(s.guards, {12})
        self.assertEqual(s.helpful, {1,8})
    def test_legacy_preserved(self):
        payload = {"spell_cast_type":101, "hit_event":"strong", "statuses":{}}
        self.assertEqual(SessionAuthority.from_state({}).filter_legacy(payload), (payload, ()))
    def test_paired_fields_held_but_local_guard_preserved(self):
        payload = {"spell_cast_type":101, "spell_type":101, "technick_use_type":12,
                   "item_type":1, "status_event":"burn", "statuses":{}, "hit_event":"strong", "hp":500}
        clean, held = SessionAuthority.from_state(self.state).filter_legacy(payload)
        self.assertEqual(clean, {"technick_use_type":12,"hp":500})
        self.assertEqual(set(held), {"spell_cast_type","spell_type","item_type","status_event","hit_event"})
        self.assertIn("spell_type", payload)
    def test_session_hold_independent_of_revision(self):
        s = SessionAuthority.from_state({"paired_abilities":{}, "mixed_npc_session": True})
        self.assertTrue(s.paired)
        self.assertFalse(s.mixed_transport_ready)
        self.assertTrue(s.legacy_hold("technick_use_type", 12))
    def test_malformed_runtime(self):
        s = SessionAuthority.from_state({**self.state, "combat_runtime_id":"invalid"})
        self.assertFalse(s.mixed_transport_ready)
    def test_nonmixed_not_held(self):
        s = SessionAuthority.from_state({"osc_release":self.state["osc_release"]})
        self.assertFalse(s.mixed)
        self.assertFalse(s.paired)
