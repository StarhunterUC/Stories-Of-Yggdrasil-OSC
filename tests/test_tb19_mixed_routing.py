import queue
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock

from stories_yggdrasil_osc.app import StoriesOSCApp
from stories_yggdrasil_osc.sam_client import SamClient
from stories_yggdrasil_osc.session_authority import SessionAuthority


class MixedRoutingTests(unittest.TestCase):
    def setUp(self):
        self.app = StoriesOSCApp.__new__(StoriesOSCApp)
        self.app.controller = NS(telemetry={"avatar_npc_mode": False})
        self.app.remote_state = {
            "osc_release":{"protocol":21,"handshake_revision":11},
            "mixed_npc_session":True, "combat_runtime_id":"a"*32,
            "combat_runtime_session":"session", "combat_runtime_avatar_id":"avtr_a",
            "profile_mode":"npc", "npc":{"enemy_key":"wolf"}, "combat_enabled":True,
            "paired_abilities":{"helpful_item_ids":[1]},
        }
        self.app.config = {"npc_mode":{"enabled":True,"enemy_key":"wolf"},
                           "sam":{"enabled":True,"token":"test"}}
        self.app.sam_client_session = "session"
        self.app.last_avatar_id = "avtr_a"
        self.app.avatar_compatibility = NS(protocol=21, supports_isolated_native_hits=True)
        self.app.state = NS(combat_enabled=True)
        self.app.sam_client = Mock()
        self.app._append_activity = Mock()
        self.app._consume_hit_telemetry = Mock()
        self.app._pulse_helpful_item_result = Mock()

    def test_npc_attempt_and_enemy_aligned_receipt(self):
        self.assertTrue(self.app._submit_pvp_attack_attempt(NS(metadata={"tier":"strong","source":"local_attack_volume"})))
        self.app.sam_client.pvp_attack_attempt.assert_called_once()
        self.assertEqual(self.app.sam_client.pvp_attack_attempt.call_args.kwargs, {"runtime_id":"a"*32})
        self.assertTrue(self.app._submit_authoritative_contact(NS(metadata={"hit_type":"strong","source":"direct","source_enemy":True})))
        self.app.sam_client.pvp_hit_receipt.assert_called_once()
        self.assertEqual(self.app.sam_client.pvp_hit_receipt.call_args.kwargs, {"runtime_id":"a"*32})
        self.app._consume_hit_telemetry.assert_called_once()

    def test_external_and_stale_runtime_held(self):
        self.assertTrue(self.app._submit_authoritative_contact(NS(metadata={"hit_type":"average","source":"external"})))
        self.app.last_avatar_id = "avtr_b"
        self.assertTrue(self.app._submit_authoritative_contact(NS(metadata={"hit_type":"strong","source":"direct"})))
        self.assertTrue(self.app._submit_pvp_attack_attempt(NS(metadata={"tier":"strong","source":"local_attack_volume"})))
        self.app.sam_client.pvp_hit_receipt.assert_not_called()
        self.app.sam_client.pvp_attack_attempt.assert_not_called()

    def test_transition_and_reconnect_hold(self):
        self.app.config["npc_mode"]["enabled"] = False
        self.assertEqual(self.app._mixed_runtime_id(), "")
        self.app.config["npc_mode"]["enabled"] = True
        self.app.sam_connection_state = "reconnecting"
        self.assertEqual(self.app._mixed_runtime_id(), "")

    def test_runtime_bound_helpful(self):
        self.assertTrue(self.app._submit_helpful_item_touch(NS(metadata={"item_id":1,"scope":"self"})))
        self.assertEqual(self.app.sam_client.helpful_item_self_use.call_args.kwargs, {"runtime_id":"a"*32})
        self.assertTrue(self.app._submit_helpful_item_receipt(NS(metadata={"item_id":1})))
        self.assertEqual(self.app.sam_client.helpful_item_receipt.call_args.kwargs, {"runtime_id":"a"*32})
        self.app.last_avatar_id = "avtr_b"
        self.app._submit_helpful_item_touch(NS(metadata={"item_id":1,"scope":"other"}))
        self.app.sam_client.helpful_item_attempt.assert_not_called()

    def test_duplicate_pulse_is_scoped_to_runtime(self):
        event = NS(metadata={"tier":"weak","source":"local_attack_volume"})
        self.app._submit_pvp_attack_attempt(event)
        self.app._submit_pvp_attack_attempt(event)
        self.assertEqual(self.app.sam_client.pvp_attack_attempt.call_count, 1)
        self.app.remote_state["combat_runtime_id"] = "b"*32
        self.app._submit_pvp_attack_attempt(event)
        self.assertEqual(self.app.sam_client.pvp_attack_attempt.call_count, 2)

    def test_transport_keeps_legacy_payload_and_captures_runtime(self):
        c = SamClient(queue.Queue(), {"token":"test","enabled":True})
        def wire():
            command, payload = c._commands.get_nowait()
            self.assertIn("_queue_generation", payload)
            self.assertIn("_queue_time", payload)
            return command, {k:v for k,v in payload.items() if not k.startswith("_queue_")}
        c.pvp_attack_attempt("weak","old")
        self.assertEqual(wire(), ("pvp_attack_attempt",{"tier":"weak","event_id":"old"}))
        c.pvp_hit_receipt("strong","new",runtime_id="a"*32)
        self.assertEqual(wire(), ("pvp_hit_receipt",{"tier":"strong","event_id":"new","runtime_id":"a"*32}))
        c.helpful_item_attempt(1,"item",runtime_id="b"*32)
        self.assertEqual(wire(), ("helpful_item_attempt",{"item_id":1,"event_id":"item","runtime_id":"b"*32}))
