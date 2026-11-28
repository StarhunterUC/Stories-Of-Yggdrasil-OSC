import queue
import time
import unittest
from unittest.mock import Mock
from stories_yggdrasil_osc.sam_client import SamClient

class QueueGenerationTests(unittest.TestCase):
    def setUp(self):
        self.c = SamClient(queue.Queue(), {"base_url":"https://example.invalid","token":"old","enabled":True})
        self.c._request = Mock(return_value={"pending":False,"applied":True})

    def test_avatar_or_profile_switch_discards_unsent(self):
        self.c.pvp_attack_attempt("spell:101","a",runtime_id="old")
        self.c.invalidate_queued_contacts()
        self.c._do_command(*self.c._commands.get_nowait())
        self.c._request.assert_not_called()
        self.assertEqual(self.c.event_queue.get_nowait().data["reason_code"],"local_queue_invalidated")

    def test_relink_never_sends_old_contact_under_new_token(self):
        self.c.helpful_item_attempt(1,"b")
        self.c.reconfigure({"base_url":"https://example.invalid","token":"new","enabled":True})
        self.c._do_command(*self.c._commands.get_nowait())
        self.c._request.assert_not_called()

    def test_old_queued_contact_expires(self):
        self.c.pvp_hit_receipt("strong","c")
        cmd,payload = self.c._commands.get_nowait()
        payload["_queue_time"] = time.monotonic()-3
        self.c._do_command(cmd,payload)
        self.c._request.assert_not_called()

    def test_queue_metadata_never_reaches_server(self):
        self.c.pvp_hit_receipt("technick:42","d",runtime_id="runtime")
        self.c._do_command(*self.c._commands.get_nowait())
        self.assertEqual(self.c._request.call_args.kwargs["payload"],
                         {"tier":"technick:42","event_id":"d","runtime_id":"runtime"})
        self.assertEqual(self.c._request.call_args.kwargs["config_override"]["token"],"old")
