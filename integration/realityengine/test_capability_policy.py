"""Independent capability scope, signature-preserving gateway and recovery checks."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
import uuid
import sys
from btm_simulator import canonical,signature
from capability_policy import CapabilityPolicy
from specialist_adapter import SpecialistTaskAdapter
from durable_plant import DurablePlant
from provisioning import SourceFleet
from readback_recovery import RecoveryJournal,RecoverableControl
from test_source_control import PE

ROOT=Path(__file__).parent
TOOLS=ROOT.parents[2]/'RealityEngine_Machines/machine_factory/domains/energyInfrastructure/tools'
sys.path.insert(0,str(TOOLS))
try:from command_intent_store import CommandIntentStore
except ImportError:CommandIntentStore=None

class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.manifest=json.loads((ROOT/'all-assets-manifest.json').read_text());self.policy=CapabilityPolicy(self.manifest)
    def test_eight_actuator_kinds_and_explicit_breaker_denial(self):
        d=self.policy.describe();self.assertEqual(len(d['capabilities']),8)
        self.assertIn({'assetId':'breaker','reason':'SEPARATE_CONTACT_AND_RECLOSURE_QUALIFICATION_REQUIRED'},d['denied'])
        for a,op in [('breaker','set_closed'),('critical','set_load_kw'),('protection','reset'),('controller','edit_schedule')]:
            with self.assertRaises(ValueError):self.policy.capability({'assetId':a,'operation':op})
    def test_native_owls_representation_matches_configured_capabilities(self):
        import xml.etree.ElementTree as ET
        description=self.policy.describe()['nativeRepresentation'];root=ET.fromstring(description['content'])
        self.assertEqual(len(root.findall('{http://www.daml.org/services/owl-s/1.1/Service.owl#}Service')),9)
        self.assertEqual(hashlib.sha256(description['content'].encode()).hexdigest(),description['sha256'])
        self.assertIn('UNQUALIFIED_LIVE_BINDING',description['content'])

    def test_no_implicit_mapping_or_wrong_source_alias(self):
        m=deepcopy(self.manifest)
        for d in m['devices']:d['points']=[p for p in d['points'] if not(p['assetId']=='ev' and p['property']=='connected')]
        policy=CapabilityPolicy(m)
        with self.assertRaises(ValueError):policy.capability({'assetId':'ev','operation':'set_connected'})
    def test_binary_readback_is_exact_not_analogue_tolerance(self):
        source=next(r for r in self.policy.rows if r['assetId']=='ev')['observations'][0]
        self.assertFalse(self.policy.readback_matches({}, {source:'.9999'},{source:'1'}))
    def test_gateway_never_claims_completion_from_dispatch_or_retries_uncertainty(self):
        command={'intentId':'task','assetId':'ev','operation':'set_connected'};cap=self.policy.capability(command)
        task={'taskId':'task','capabilityId':cap['capabilityId'],'grant':{'command':command},'signature':'owner-signed-value'};calls=[]
        def call(name,args):calls.append((name,args));return {'isError':False,'structuredContent':{'intentId':'task','status':'PENDING_BACNET_READBACK'}}
        call.endpoint_identity_sha256='1'*64
        adapter=SpecialistTaskAdapter(self.policy,call,lambda *a:True);self.assertEqual(adapter.dispatch(task)['state'],'working')
        self.assertEqual(calls[0][1]['signature'],task['signature'])
        with self.assertRaises(ValueError):adapter.dispatch(task)
        with self.assertRaises(ValueError):adapter.complete('task')
        self.assertEqual(len(calls),2)
    def test_gateway_wrong_task_capability_or_receipt_join_refuses(self):
        c={'intentId':'one','assetId':'ev','operation':'set_connected'};cap=self.policy.capability(c)
        task={'taskId':'one','capabilityId':'wrong','grant':{'command':c},'signature':'x'}
        def call(*a):self.fail('must not send')
        call.endpoint_identity_sha256='1'*64
        adapter=SpecialistTaskAdapter(self.policy,call,lambda *a:True)
        with self.assertRaises(ValueError):adapter.dispatch(task)

    def test_guardian_denial_consumes_attempt_and_unbound_transport_is_refused(self):
        def call(*a):self.fail('must not send')
        with self.assertRaises(ValueError):SpecialistTaskAdapter(self.policy,call,lambda *a:True)
        call.endpoint_identity_sha256='1'*64
        adapter=SpecialistTaskAdapter(self.policy,call,lambda *a:False)
        command={'intentId':'denied','assetId':'ev','operation':'set_connected'}
        task={'taskId':'denied','capabilityId':self.policy.capability(command)['capabilityId'],'grant':{'command':command},'signature':'x'}
        with self.assertRaises(ValueError):adapter.dispatch(task)
        with self.assertRaisesRegex(ValueError,'already consumed'):adapter.dispatch(task)

@unittest.skipIf(CommandIntentStore is None,'Actual sibling domain intent store unavailable')
class PerAssetRecovery(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.m=json.loads((ROOT/'all-assets-manifest.json').read_text());self.owner=str(uuid.uuid4());self.path=Path(tmp.name)/'model'
        self.store=DurablePlant(self.path,self.m,self.owner,create=True);self.store.step(1000)
        self.policy=CapabilityPolicy(self.m);self.pe=PE();self.lock=threading.RLock();self.peer='1'*64
        self.authority=b'a'*32;self.actuator=b'b'*32;self.journal=RecoveryJournal(self.store,CommandIntentStore,create=True)
        def reader(device,points):
            values={p['sourceId']:p for p in self.store.observe()['points']}
            d=next(d for d in self.m['devices'] if d['deviceInstance']==device)
            mapping={p['instance']:p for p in d['points']}
            return {p['instance']:{'value':values[mapping[p['instance']]['sourceId']]['value'],'units':p['bacnetUnits'],'reliability':'no-fault-detected','outOfService':False} for p in points}
        self.bridge=SourceFleet(self.m,{d['id']:reader for d in self.m['devices']},self.pe);self.bridge.provision();self.bridge.collect()
        self.control=self.control_for_store()
    def control_for_store(self):
        return RecoverableControl(self.bridge,self.store,self.lock,lambda:self.store.step(1000),self.journal,self.authority,self.actuator,self.peer,'unused-battery','unused-pcc',policy=self.policy)
    def args(self,asset,op,value,intent):
        o=self.bridge.fresh();now=int(time.time()*1000)
        grant={'command':{'intentId':intent,'runId':self.m['runId'],'assetId':asset,'operation':op,'value':value,'issuedAtMs':now,'expiresAtMs':now+1000},'peerSHA256':self.peer,'collectorEpoch':o['collectorEpoch'],'observationSequence':o['sequence']}
        return {'grant':grant,'signature':signature(grant,self.authority)}
    def test_each_granted_kind_gets_only_fresh_matching_readback(self):
        operations=[('battery','dispatch_kw','2'),('flexible','set_load_kw','1'),('evse','set_charge_kw','.5'),('hvac','set_load_kw','.5'),('thermal','dispatch_kw','-.5'),('pv','set_limit_fraction','.25'),('ev','set_connected','0'),('inverter','set_enabled','0')]
        for i,(a,op,v) in enumerate(operations):
            with self.subTest(asset=a):
                self.bridge.collect();args=self.args(a,op,v,'intent-'+str(i));result=self.control.dispatch(args,self.peer)
                with self.assertRaises(ValueError):self.control.confirm(result['intentId'])
                self.bridge.collect();receipt=self.control.confirm(result['intentId'])
                self.assertEqual(receipt['confirmationScope'],'ASSET_POSTCONDITION_ONLY');self.assertEqual(self.journal.lookup(result['intentId'])['phase'],'ACKNOWLEDGED')
                with self.assertRaises(ValueError):self.control.dispatch(args,self.peer)
    def test_wrong_signature_peer_and_unsupported_scope_have_no_effect_or_reservation(self):
        before=self.store.observe()
        for args,peer in [(dict(self.args('ev','set_connected','0','one'),signature='wrong'),self.peer),(self.args('ev','set_connected','0','two'),'2'*64),(self.args('breaker','set_closed','0','three'),self.peer)]:
            with self.assertRaises(ValueError):self.control.dispatch(args,peer)
        self.assertEqual(self.store.observe(),before);self.assertEqual(self.journal.rows(),[])
    def test_known_infeasible_ev_charge_is_refused_before_reservation(self):
        result=self.control.dispatch(self.args('ev','set_connected','0','disconnect'),self.peer)
        self.bridge.collect();self.control.confirm(result['intentId']);self.bridge.collect()
        before=self.store.observe()
        with self.assertRaises(ValueError):self.control.dispatch(self.args('evse','set_charge_kw','1','unplugged-charge'),self.peer)
        self.assertIsNone(self.journal.lookup('unplugged-charge'));self.assertEqual(self.store.observe(),before)

    def test_nonstorage_reopen_uses_fresh_readback_without_redispatch(self):
        result=self.control.dispatch(self.args('ev','set_connected','0','recover-ev'),self.peer);effect=self.store.applied_receipt('recover-ev')
        self.store=DurablePlant(self.path,self.m,self.owner);self.journal=RecoveryJournal(self.store,CommandIntentStore);self.control=self.control_for_store()
        self.control.prepare_readback('recover-ev')
        with self.assertRaises(ValueError):self.control.confirm('recover-ev')
        self.bridge.collect();self.control.confirm('recover-ev');self.assertEqual(self.store.applied_receipt('recover-ev'),effect)

if __name__=='__main__':unittest.main()
