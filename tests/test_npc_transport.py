import copy
import unittest
from pathlib import Path
from stories_yggdrasil_osc.combat import CombatState
from stories_yggdrasil_osc.config import DEFAULT_CONFIG
from stories_yggdrasil_osc.controller import BridgeController
from stories_yggdrasil_osc.avatar_compatibility import UnityAvatarCompatibility

class NpcTransportTests(unittest.TestCase):
    def fixture(self, authoritative=True):
        cfg=copy.deepcopy(DEFAULT_CONFIG)
        cfg['sam'].update(enabled=authoritative,token='detached-test' if authoritative else '',authoritative_vrc_damage=True)
        state=CombatState(maximum_hp=100,current_hp=100,damage_values=cfg['combat']['damage'],
            invulnerability_seconds=0,critical_hp_percent=.25,status_rules=cfg['statuses'],combat_enabled=True)
        events=[]; sent=[]
        c=BridgeController(config=cfg,state=state,send_parameter=lambda n,v:sent.append((n,v)),pulse_parameter=lambda *a:None,event_sink=events.append)
        return c,state,events,sent
    @staticmethod
    def osc(c,param,value,t):
        c.handle_osc('/avatar/parameters/'+param,(value,),t)
    def test_four_isolated_tiers(self):
        for tier in ('Weak','Average','Strong','Critical'):
            with self.subTest(tier=tier):
                c,s,events,_=self.fixture()
                self.osc(c,'SoY_NpcHit'+tier,True,1)
                c.tick(1.2)
                hits=[e for e in events if e.event=='hit_contact']
                self.assertEqual(len(hits),1)
                self.assertEqual(hits[0].metadata['hit_type'],tier.lower())
                self.assertTrue(hits[0].metadata['npc_intent'])
                self.assertEqual(hits[0].metadata['source'],'npc')
                self.assertEqual(s.current_hp,100)
    def test_same_held_overlap_does_not_repeat_even_after_cooldown(self):
        c,s,events,_=self.fixture()
        self.osc(c,'SoY_NpcHitWeak',True,1);c.tick(1.2)
        for now in (1.3,2.5,5.0):
            self.osc(c,'SoY_NpcHitWeak',True,now);c.tick(now+.2)
        self.assertEqual(sum(e.event=='hit_contact' for e in events),1)
        self.osc(c,'SoY_NpcHitWeak',False,5.4)
        self.osc(c,'SoY_NpcHitWeak',True,5.5);c.tick(5.7)
        self.assertEqual(sum(e.event=='hit_contact' for e in events),2)
    def test_bounce_and_ordinary_tier_share_cooldown(self):
        c,s,events,_=self.fixture()
        self.osc(c,'SoY_NpcHitAverage',True,1);c.tick(1.2)
        self.osc(c,'SoY_NpcHitAverage',False,1.3);self.osc(c,'SoY_NpcHitAverage',True,1.31)
        self.osc(c,'SoY_HitAverage',True,1.32);c.tick(1.5)
        self.assertEqual(sum(e.event=='hit_contact' for e in events),1)
    def test_not_authoritative_never_local_hp_damage(self):
        c,s,events,_=self.fixture(False)
        self.osc(c,'SoY_NpcHitCritical',True,1);c.tick(1.2)
        self.assertEqual(s.current_hp,100)
        self.assertFalse(any(e.event=='hit_contact' for e in events))
    def test_authority_lost_after_queue(self):
        c,s,events,_=self.fixture()
        self.osc(c,'SoY_NpcHitWeak',True,1);c.config['sam']['enabled']=False;c.tick(1.2)
        self.assertEqual(s.current_hp,100)
        self.assertFalse(any(e.event=='hit_contact' for e in events))
    def test_combat_closed(self):
        c,s,events,_=self.fixture()
        self.osc(c,'SoY_CombatEnabled',False,1)
        self.osc(c,'SoY_NpcHitCritical',True,1.1);c.tick(1.3)
        self.assertFalse(any(e.event=='hit_contact' for e in events))
    def test_direct_npc_mode_suppresses_player_attempt_and_action_int(self):
        c,s,events,sent=self.fixture()
        self.osc(c,'SoY_IsNPC',True,1)
        self.osc(c,'SoY_PvPAttemptWeak',True,1.1)
        self.osc(c,'SoY_SpellType',4,1.2)
        self.osc(c,'SoY_TechnickType',1,1.3)
        self.osc(c,'SoY_ItemType',3,1.4)
        self.assertFalse(any(e.event=='pvp_attack_attempt' for e in events))
        self.assertFalse(any(e.metadata.get(k) for e in events for k in ('spell_cast_type','technick_use_type','item_use_type')))
        self.assertIn(('SoY_SpellType',0),sent)
        self.osc(c,'SoY_IsNPC',False,2)
        self.osc(c,'SoY_PvPAttemptWeak',False,2.1);self.osc(c,'SoY_PvPAttemptWeak',True,2.2)
        self.assertTrue(any(e.event=='pvp_attack_attempt' for e in events))
    def test_npc_mode_resets_on_avatar_change(self):
        c,s,events,sent=self.fixture()
        self.osc(c,'SoY_IsNPC',True,1)
        c.handle_osc('/avatar/change',('avtr_fixture',),2)
        self.assertFalse(c.telemetry['avatar_npc_mode'])
    def test_external_auto_does_not_swallow_native_npc(self):
        c,s,events,_=self.fixture()
        self.osc(c,'Health',1.0,1)
        self.osc(c,'SoY_NpcHitStrong',True,2);c.tick(2.2)
        self.assertTrue(any(e.event=='hit_contact' and e.metadata.get('npc_intent') for e in events))
    def test_ordinary_hit_unchanged(self):
        c,s,events,_=self.fixture()
        self.osc(c,'SoY_HitWeak',True,1);c.tick(1.2)
        hits=[e for e in events if e.event=='hit_contact']
        self.assertEqual(len(hits),1);self.assertFalse(hits[0].metadata['npc_intent'])
    def test_npc_marker_contract(self):
        u=UnityAvatarCompatibility()
        u.values.update(present=True,major=0,minor=5,patch=12,tb=19,tb_revision=3,protocol=21,schema_valid=True)
        self.assertFalse(u.supports_npc_contact_intent)
        u.values['tb_revision']=4
        self.assertTrue(u.supports_npc_contact_intent)
        u.values['schema_valid']=False
        self.assertFalse(u.supports_npc_contact_intent)

if __name__=='__main__':unittest.main()
