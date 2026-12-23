"""Detached tests of the actual Desktop routing and strict source builder."""
import ast
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from stories_yggdrasil_osc.combat_authority import CombatCatalog, CombatSourceHint, build_incoming_contact_event, classify_incoming_contact, new_event_id

# The production methods are compiled unchanged without opening Tk/VRChat.
parsed = ast.parse((ROOT/'stories_yggdrasil_osc/app.py').read_text(encoding='utf-8'))
cls = next(n for n in parsed.body if isinstance(n, ast.ClassDef) and n.name=='StoriesOSCApp')
methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in {'_submit_authoritative_contact','_report_source_hold'}]
assert len(methods)==2
ns = dict(globals(), EventResult=object, SessionAuthority=SimpleNamespace(from_state=lambda s:SimpleNamespace(mixed=False)))
exec(compile(ast.Module(body=methods,type_ignores=[]),'<actual Desktop methods>','exec'),ns)

class Fixture:
    _submit_authoritative_contact=ns['_submit_authoritative_contact']
    _report_source_hold=ns['_report_source_hold']
    def __init__(self, selected='', hint=None, ready=True):
        self.calls=[];self.log=[];self.consumed=0; self.ready=ready
        self.config={'combat_authority':{'incoming_npc_enemy_name':selected,'unclassified_contacts_are_enemy':True}}
        self.combat_catalog=CombatCatalog(capabilities={'npc_source_diagnostics_r1':True},enemies=[{'key':'rat','name':'Dire Rat','avatar_ids':['avtr_rat']}])
        self.combat_source_hint=hint or CombatSourceHint()
        self.controller=SimpleNamespace(prefer_native_protocol21_hits=True)
        self.avatar_compatibility=SimpleNamespace(protocol=21)
        self.combat_pending_events={}
        self.sam_client=SimpleNamespace(combat_event=lambda p:self.calls.append(('combat',p)),pvp_hit_receipt=lambda *a:self.calls.append(('pvp',a)))
    def _consume_hit_telemetry(self):self.consumed+=1
    def _combat_endpoint_ready(self):return self.ready
    def _append_activity(self,*a):self.log.append(a)
    def hit(self, enemy=False, source='direct', **kw):
        return self._submit_authoritative_contact(SimpleNamespace(metadata=dict(source_enemy=enemy,source=source,hit_type='weak',**kw)))

def hint(kind='npc',avatar='avtr_rat',name='Dire Rat'):
    return CombatSourceHint(kind=kind,avatar_id=avatar,enemy_name=name,received_at=time.monotonic())

class Tests(unittest.TestCase):
    def held(self,f,code):
        self.assertEqual(f.consumed,1)
        self.assertEqual(len(f.calls),1)
        kind,p=f.calls[0];self.assertEqual(kind,'combat')
        self.assertEqual(p['source'],{'kind':'unresolved','reason_code':code})
        self.assertFalse(f.combat_last_result['registered'])
        self.assertFalse(f.combat_source_hint.kind)
        self.assertFalse(f.combat_pending_events)
    def test_registered_hint(self):
        f=Fixture(hint=hint());self.assertTrue(f.hit(True));self.assertEqual(f.calls[0][1]['source'],{'kind':'npc','avatar_id':'avtr_rat','enemy_name':'Dire Rat'});self.assertEqual(f.consumed,1)
        self.assertFalse(f.combat_source_hint.kind)
    def test_unregistered_never_substituted_even_if_rat_selected(self):
        f=Fixture('Dire Rat',hint(avatar='avtr_unknown'));f.hit(True);self.held(f,'npc_unregistered')
    def test_missing_identity(self):
        f=Fixture();f.hit(True);self.held(f,'npc_identity_missing')
    def test_missing_enemy_alignment_when_npc_expected(self):
        f=Fixture('Dire Rat');f.hit();self.held(f,'npc_alignment_missing')
    def test_generic_unclassified_not_enemy_fallback(self):
        f=Fixture('');f.hit(source='external');self.held(f,'source_unclassified')
    def test_valid_manual_single_source(self):
        f=Fixture('Dire Rat');f.hit(True);self.assertEqual(f.calls[0][1]['source']['avatar_id'],'avtr_rat')
        self.assertIn('manual single-source scene',f.log[-1][1])
    def test_stale_selected_id(self):
        f=Fixture('Dire Rat');f.config['combat_authority']['incoming_npc_avatar_id']='avtr_old';f.hit(True);self.held(f,'npc_binding_invalid')
    def test_multi_mapping_without_exact_id(self):
        f=Fixture('Dire Rat');f.combat_catalog.enemies[0]['avatar_ids'].append('avtr_rat2');f.hit(True);self.held(f,'npc_binding_invalid')
    def test_ambiguous_mapping(self):
        f=Fixture(hint=hint());f.combat_catalog.enemies.append({'name':'Other','avatar_ids':['avtr_rat']});f.hit(True);self.held(f,'npc_binding_ambiguous')
    def test_conflict(self):
        f=Fixture(hint=hint(kind='player'));f.hit(True);self.held(f,'npc_identity_conflict')
    def test_wrong_name(self):
        f=Fixture(hint=hint(name='Different'));f.hit(True);self.held(f,'npc_identity_conflict')
    def test_player_pairing_unchanged(self):
        f=Fixture();f.hit();self.assertEqual(f.calls[0][0],'pvp');self.assertEqual(f.consumed,1)
    def test_no_catalog_fails_closed(self):
        f=Fixture(ready=False);f.hit(True);self.held(f,'source_authority_unavailable')
    def test_old_server_no_diagnostic_payload(self):
        f=Fixture();f.combat_catalog.capabilities={};f.hit(True);self.assertEqual(f.calls,[]);self.assertEqual(f.consumed,1)
    def test_new_explicit_npc_marker_does_not_use_selected_profile(self):
        f=Fixture('Dire Rat');f.hit(source='npc',npc_intent=True);self.held(f,'npc_identity_missing')
    def test_new_explicit_mapped_npc_marker(self):
        f=Fixture(hint=hint());f.hit(source='npc',npc_intent=True)
        self.assertEqual(f.calls[0][1]['source']['avatar_id'],'avtr_rat')
        self.assertEqual(f.calls[0][1]['source']['kind'],'npc')
    def test_new_explicit_unregistered_npc_marker(self):
        f=Fixture('Dire Rat',hint(avatar='avtr_unknown'));f.hit(source='npc',npc_intent=True);self.held(f,'npc_unregistered')
    def test_new_explicit_npc_marker_never_uses_npc_target_fallback(self):
        f=Fixture(hint=hint());f.config['npc_mode']={'enabled':True}
        f.hit(source='npc',npc_intent=True);self.held(f,'source_unclassified')
    def test_future_npc_intent_no_pvp(self):
        f=Fixture();f.hit(npc_intent=True);self.held(f,'npc_identity_missing')

if __name__=='__main__':unittest.main(verbosity=2)
