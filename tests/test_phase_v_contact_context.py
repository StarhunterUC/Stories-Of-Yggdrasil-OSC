from stories_yggdrasil_osc.avatar_compatibility import UnityAvatarCompatibility
from stories_yggdrasil_osc.sam_client import SamClient
from unittest.mock import patch
import queue
import time

def test_beacon_cannot_override_explicit_invalid_schema():
    marker=UnityAvatarCompatibility()
    marker.observe_parameter("SoY_UnitySchemaValid", False)
    marker.observe_parameter("SoY_UnityMarkerBeacon", 121)
    assert not marker.compatible
    marker.observe_parameter("SoY_UnitySchemaValid", True)
    assert marker.compatible

def test_beacon_preserves_explicit_version_and_protocol():
    marker=UnityAvatarCompatibility()
    for key,val in (("SoY_UnityToolPatch",12),("SoY_UnityToolTB",19),("SoY_UnityToolTBRevision",0),("SoY_ProtocolVersion",21)):
        marker.observe_parameter(key,val)
    marker.observe_parameter("SoY_UnityMarkerBeacon",122)
    assert marker.tool_version=="v0.5.12 TB19"
    assert marker.supports_isolated_native_hits
    marker.observe_parameter("SoY_ProtocolVersion",22)
    marker.observe_parameter("SoY_UnityMarkerBeacon",121)
    assert not marker.compatible
    marker.reset()
    marker.observe_parameter("SoY_UnityMarkerBeacon",121)
    assert marker.compatible

def client():
    return SamClient(queue.Queue(),{})

def test_old_queued_contact_dropped_after_context_change():
    c=client()
    c.pvp_attack_attempt("average","evt")
    cmd,payload=c._commands.get_nowait()
    c.invalidate_contact_context()
    with patch.object(c,"_request") as req:
        c._do_command(cmd,payload)
        req.assert_not_called()
    assert not c.event_queue.get_nowait().ok

def test_status_only_get_never_resends_contact():
    c=client()
    c.pvp_status("evt",runtime_id="runtime",source="pvp_hit_receipt",deadline=time.monotonic()+10,epoch=c.contact_epoch)
    cmd,payload=c._commands.get_nowait()
    with patch.object(c,"_request",return_value={"applied":True,"pending":False}) as req:
        c._do_command(cmd,payload)
        req.assert_called_once_with("GET","/pvp/status?event_id=evt",use_auth=True,timeout=3.0)
    e=c.event_queue.get_nowait()
    assert e.kind=="pvp_handshake" and e.source=="pvp_hit_receipt" and e.data["event_id"]=="evt"

def test_periodic_full_snapshot_observes_out_of_band_scope_changes():
    c=client()
    c._last_revision=42
    c._last_full_state_at=time.monotonic()-16
    assert c._poll_path()=="/state"
