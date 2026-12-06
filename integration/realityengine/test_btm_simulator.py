import unittest
from copy import deepcopy
from btm_simulator import Plant, signature, D

KEY=b'isolated-test-authority-key-not-for-deployment'
PROFILE={'runId':'synthetic.btm.test','syntheticOnly':True,'assets':[
 {'id':'pcc','kind':'pcc'},
 {'id':'load','kind':'critical_load','parameters':{'rated_kw':'5'}},
 {'id':'pv','kind':'pv','parameters':{'rated_kw':'2'}},
 {'id':'battery','kind':'storage','parameters':{'rated_kw':'4','capacity_kwh':'10','stored_kwh':'5'}},
 {'id':'breaker','kind':'breaker'}, {'id':'protection','kind':'protection'}]}

def command(**changes):
    return {'intentId':'one','runId':PROFILE['runId'],'assetId':'battery','operation':'dispatch_kw','value':'3','issuedAtMs':0,'expiresAtMs':1000,**changes}

class PlantTests(unittest.TestCase):
    def test_load_pv_storage_balance_and_energy(self):
        p=Plant(PROFILE);c=command();p.dispatch(c,signature(c,KEY),KEY,0);s=p.step(60000)
        self.assertEqual(p.grid_kw,0);self.assertEqual(D(p.assets['battery']['parameters']['stored_kwh']),D('4.95'))
        self.assertFalse(s['nativeBACnetReadback']);self.assertFalse(s['domainAdmission'])
    def test_deterministic_trace(self):self.assertEqual(Plant(PROFILE).step(1000),Plant(PROFILE).step(1000))
    def test_bad_signature_no_state_change(self):
        p=Plant(PROFILE);before=deepcopy(p.assets)
        with self.assertRaises(ValueError):p.dispatch(command(),'bad',KEY,0)
        self.assertEqual(p.assets,before)
    def test_expiry_and_run_scope(self):
        for c,t in [(command(),1000),(command(runId='wrong'),0)]:
            with self.assertRaises(ValueError):Plant(PROFILE).dispatch(c,signature(c,KEY),KEY,t)
    def test_limits_no_state_change(self):
        p=Plant(PROFILE);c=command(value='5');before=p.snapshot()
        with self.assertRaises(ValueError):p.dispatch(c,signature(c,KEY),KEY,0)
        self.assertEqual(p.snapshot(),before)
    def test_idempotent_and_conflicting_replay(self):
        p=Plant(PROFILE);c=command();p.dispatch(c,signature(c,KEY),KEY,0)
        self.assertTrue(p.dispatch(c,signature(c,KEY),KEY,0)['replayed'])
        c['value']='2'
        with self.assertRaises(ValueError):p.dispatch(c,signature(c,KEY),KEY,0)
    def test_protection_blocks_command_and_energy_drain(self):
        p=Plant(PROFILE);p.assets['protection']['state']['tripped']=True;c=command()
        with self.assertRaises(ValueError):p.dispatch(c,signature(c,KEY),KEY,0)
        p.assets['battery']['state']['dispatch_kw']='3';p.step(1000)
        self.assertEqual(p.assets['battery']['parameters']['stored_kwh'],'5');self.assertEqual(p.grid_kw,0)
    def test_island_imbalance_is_not_healthy(self):
        p=Plant(PROFILE);c=command(assetId='breaker',operation='set_closed',value='0');p.dispatch(c,signature(c,KEY),KEY,0)
        self.assertTrue(all(x['quality']=='UNQUALIFIED_ISLAND_BALANCE' for x in p.step(1000)['points']))
    def test_no_model_authorized_flag_bypass(self):
        c=command(authorized=True)
        with self.assertRaises(ValueError):Plant(PROFILE).dispatch(c,signature(c,KEY),KEY,0)
    def test_reject_duplicate_and_non_synthetic(self):
        q=deepcopy(PROFILE);q['assets'].append(q['assets'][0])
        with self.assertRaises(ValueError):Plant(q)
        q=deepcopy(PROFILE);q['syntheticOnly']=False
        with self.assertRaises(ValueError):Plant(q)

if __name__=='__main__':unittest.main()
