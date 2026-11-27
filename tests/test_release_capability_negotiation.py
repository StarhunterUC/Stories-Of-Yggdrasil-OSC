from stories_yggdrasil_osc.app import StoriesOSCApp

def test_paired_capability_negotiation_fails_closed():
    ready=StoriesOSCApp._paired_release_ready
    caps=dict(protocol=21,handshake_revision=11,pvp_handshake=True,mixed_npc_sessions=True,
              paired_abilities_opt_in=True,event_status_lookup=True,helpful_item_routes=True,helpful_item_self=True)
    assert ready({"osc_release":caps},helpful=True)
    assert not ready({})
    assert not ready({"osc_release":{**caps,"handshake_revision":10}})
    assert not ready({"osc_release":{**caps,"protocol":20}})
    assert not ready({"osc_release":{**caps,"helpful_item_routes":False}},helpful=True)
    assert ready({"osc_release":{**caps,"helpful_item_routes":False}})
