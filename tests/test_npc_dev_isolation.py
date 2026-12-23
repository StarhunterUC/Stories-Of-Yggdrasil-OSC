import os
import queue
from unittest.mock import patch
from stories_yggdrasil_osc.update_manager import UpdateManager

def test_npc_dev_artifact_disables_update_checks_and_installation():
    events = queue.Queue()
    manager = UpdateManager(events, "0.8.22-prebuild.16")
    with patch.dict(os.environ, {"SOY_NPC_DEV_TEST": "1"}), patch("stories_yggdrasil_osc.update_manager.threading.Thread") as thread:
        manager.check("StarhunterUC/Stories-Of-Yggdrasil-OSC")
        manager.download_and_install({"asset_url": "unused"})
        thread.assert_not_called()
    assert not manager.busy
    assert events.get_nowait().kind == "update_error"
    assert events.get_nowait().kind == "update_error"
