import queue
import unittest
from unittest.mock import Mock
from stories_yggdrasil_osc.sam_client import SamClient, SamEvent
from stories_yggdrasil_osc.app import StoriesOSCApp

class Fake(SamClient):
    def __init__(self):
        super().__init__(queue.Queue(), {"base_url":"https://example.invalid", "token":"t", "enabled":True})
        self._paired_status_supported = True
        self.calls = []
        self.responses = []
    def _request(self, method, path, **kwargs):
        self.calls.append((method,path,kwargs))
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

class PairedResultTests(unittest.TestCase):
    def test_pending_resolves_by_get_original_id(self):
        c = Fake()
        c.responses = [{"pending":True,"applied":False},
                       {"pending":False,"applied":True,"event_id":"a","damage":10}]
        c._do_command("pvp_attack_attempt", {"event_id":"a","tier":"spell:101","runtime_id":"x"})
        self.assertTrue(c.event_queue.get_nowait().data["pending"])
        p = c._paired_pending["a"]
        c._poll_paired_contact(p.due)
        self.assertEqual(c.calls[1][:2], ("GET","/pvp/status?event_id=a"))
        self.assertEqual(c.event_queue.get_nowait().data["damage"], 10)
        self.assertEqual(c._paired_pending,{})
        self.assertEqual(sum(x[0]=="POST" for x in c.calls),1)

    def test_timeout_and_404_never_replay_or_assert_expired(self):
        c = Fake()
        c.responses = [RuntimeError("timeout"), RuntimeError("Sam.py HTTP 404: missing")]
        c._do_command("helpful_item_attempt", {"event_id":"b","item_id":1})
        self.assertTrue(c.event_queue.get_nowait().data["pending"])
        p = c._paired_pending["b"]
        c._poll_paired_contact(p.due)
        self.assertTrue(c.event_queue.empty())
        c._poll_paired_contact(p.started+46)
        r = c.event_queue.get_nowait()
        self.assertIsNone(r.data["applied"])
        self.assertTrue(r.data["resolution_uncertain"])
        self.assertNotIn("result_code",r.data)
        self.assertEqual(len(c.calls),2)

    def test_confirmed_expiry_is_helpful_receipt(self):
        c = Fake()
        c.responses = [{"pending":True,"applied":False},
                       {"pending":False,"applied":False,"event_id":"c","reason_code":"expired"}]
        c._do_command("helpful_item_receipt", {"event_id":"c","item_id":1})
        c.event_queue.get_nowait()
        c._poll_paired_contact(c._paired_pending["c"].due)
        r = c.event_queue.get_nowait()
        self.assertEqual(r.source,"helpful_item_receipt")
        self.assertEqual(r.data["result_code"],6)

    def test_relink_discards_old_lookup(self):
        c = Fake()
        c.responses = [{"pending":True,"applied":False}]
        c._do_command("pvp_hit_receipt", {"event_id":"d","tier":"weak"})
        due = c._paired_pending["d"].due
        c.reconfigure({"base_url":"https://example.invalid","token":"new","enabled":True})
        c._poll_paired_contact(due)
        self.assertEqual(len(c.calls),1)
        self.assertFalse(c._paired_pending)

    def test_self_item_uncertain_not_looked_up(self):
        c = Fake()
        c.responses = [RuntimeError("timeout")]
        c._do_command("helpful_item_self", {"event_id":"e","item_id":1})
        self.assertTrue(c.event_queue.get_nowait().data["resolution_uncertain"])
        self.assertFalse(c._paired_pending)

    def test_definite_rejection(self):
        c = Fake()
        c.responses = [RuntimeError("Sam.py HTTP 409: scope denied")]
        c._do_command("pvp_attack_attempt", {"event_id":"f","tier":"weak"})
        r = c.event_queue.get_nowait()
        self.assertFalse(r.ok)
        self.assertFalse(r.data["applied"])
        self.assertFalse(c._paired_pending)

    def test_server_support_required_for_lookup(self):
        c = Fake()
        c._paired_status_supported = False
        c.responses = [{"pending":True,"applied":False}]
        c._do_command("pvp_attack_attempt", {"event_id":"g","tier":"weak"})
        self.assertTrue(c.event_queue.get_nowait().data["pending"])
        self.assertFalse(c._paired_pending)

    def test_ui_terminal_dedup_and_no_effect_refresh(self):
        a = StoriesOSCApp.__new__(StoriesOSCApp)
        a._append_activity = Mock()
        a._pulse_helpful_item_result = Mock()
        a.sam_client = Mock()
        a.combat_pending_events = {"a":{}, "alias":{}}
        a._handle_paired_result(SamEvent("pvp_handshake",True,"waiting",{"event_id":"a","pending":True}, "pvp_attack_attempt"))
        a._handle_paired_result(SamEvent("pvp_handshake",True,"resisted",{"event_id":"a","canonical_event_id":"a","pending":False,"applied":False,"ability_name":"Silence"}, "pvp_attack_attempt"))
        a._handle_paired_result(SamEvent("pvp_handshake",True,"resisted",{"event_id":"alias","canonical_event_id":"a","pending":False,"applied":False}, "pvp_attack_attempt"))
        self.assertEqual(a._append_activity.call_count,2)
        a.sam_client.pull.assert_called_once()
        self.assertEqual(a.combat_pending_events,{})
        a._handle_paired_result(SamEvent("helpful_item",True,"unknown",{"event_id":"item","resolution_uncertain":True,"applied":None}, "helpful_item_receipt"))
        a._pulse_helpful_item_result.assert_not_called()
