import copy
import importlib.util
from pathlib import Path
import pytest
P=Path(__file__).resolve().parents[1]/"server_prototypes"/"physical_recast"
def load(name):
    spec=importlib.util.spec_from_file_location(name,P/(name+".py"))
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
r=load("osc_physical_recast_v1")
p=load("stage_patch")

def test_all_tiers_and_targets_share_actor_bucket():
    actor={}
    r.reserve_physical(actor,now=100)
    for t in (100,101,104.999):
        with pytest.raises(ValueError,match="recast"):
            r.reserve_physical(actor,now=t)
    r.reserve_physical(actor,now=105)
    assert actor[r.RECAST_KEY]["physical"]==110

def test_other_actions_untouched():
    actor={r.RECAST_KEY:{"spell":200,"technick":300}}
    r.reserve_physical(actor,now=100)
    assert actor[r.RECAST_KEY]=={"spell":200,"technick":300,"physical":105}

def test_rollback_model():
    live={}
    draft=copy.deepcopy(live)
    r.reserve_physical(draft,now=100)
    assert live=={}
    r.reserve_physical(live,now=100)

def test_separate_actors():
    a,b={},{}
    r.reserve_physical(a,now=100)
    r.reserve_physical(b,now=100)

@pytest.mark.parametrize("bad",[None,True,-1,float("nan"),float("inf"),"105"])
def test_invalid_timer(bad):
    with pytest.raises(ValueError):
        r.reserve_physical({r.RECAST_KEY:{"physical":bad}},now=100)

def test_anchors_fail_closed():
    with pytest.raises(ValueError): p.patch_standard("unexpected")
    with pytest.raises(ValueError): p.patch_mixed("unexpected")

def test_standard_insertion():
    source='def _osc_ia_commit_player_contact(source,target,action,*,pvp_scope=None):\n    def mutate(root):\n        if True:\n            a_stats=_osc24_player_stats_v52554(_copy.deepcopy(attacker))\n\ndef _osc24_audit_status_v1934():\n    pass\n'
    result=p.patch_standard(source)
    compile(result,"test","exec")
    assert 'if action["kind"]=="physical":' in result
    with pytest.raises(ValueError): p.patch_standard(result)

def test_mixed_insertion():
    source='def commit(namespace,a,b):\n    def mutate(root):\n        astats=bridge._combat_stats_snapshot(attacker) if an else namespace["_osc24_player_stats_v52554"](copy.deepcopy(attacker))\n'
    result=p.patch_mixed(source)
    compile(result,"test","exec")
    assert "reserve_physical(attacker)" in result
    with pytest.raises(ValueError): p.patch_mixed(result)
