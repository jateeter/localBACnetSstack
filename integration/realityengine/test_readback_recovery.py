"""Recovery checks use the actual domain intent fence and simulated state store."""
from decimal import Decimal
import json
import subprocess
from unittest.mock import patch
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import uuid
from btm_simulator import signature
from durable_plant import DurablePlant
from provisioning import SourceFleet
from readback_recovery import RecoveryJournal,RecoverableControl
from test_source_control import PE

TOOLS=Path(__file__).resolve().parents[3]/'RealityEngine_Machines/machine_factory/domains/energyInfrastructure/tools'
if TOOLS.is_dir():
    sys.path.insert(0,str(TOOLS))
    from command_intent_store import CommandIntentStore
else:CommandIntentStore=None


@unittest.skipIf(CommandIntentStore is None,'Actual sibling domain intent store unavailable; CI runs integration')
class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.manifest=json.loads((Path(__file__).parent/'two-device-manifest.json').read_text())
        self.owner=str(uuid.uuid4());self.root=Path(self.temp.name)/'model'
        self.store=DurablePlant(self.root,self.manifest,self.owner,create=True)
        self.store.step(100);self.pe=PE();self.lock=threading.RLock()
        self.authority=b'a'*32;self.actuator=b'b'*32;self.peer='1'*64
        self.journal=RecoveryJournal(self.store,CommandIntentStore,create=True)
        self.bridge=self.make_fleet();self.bridge.provision();self.bridge.collect()
        self.control=self.make_control()

    def make_fleet(self):
        def reader(device,points):
            snap=self.store.observe();values={p['sourceId']:p for p in snap['points']}
            mapping=next(d for d in self.manifest['devices'] if d['deviceInstance']==device)
            semantic={p['instance']:self.manifest['runId']+'.'+p['assetId']+'.'+p['property'] for p in mapping['points']}
            return {p['instance']:{'value':values[semantic[p['instance']]]['value'],
                'units':p['bacnetUnits'],'reliability':'no-fault-detected','outOfService':False} for p in points}
        return SourceFleet(self.manifest,{d['id']:reader for d in self.manifest['devices']},self.pe)

    def publish(self):self.store.step(100)

    def make_control(self):
        p=self.manifest['runId']+'.'
        return RecoverableControl(self.bridge,self.store,self.lock,self.publish,self.journal,
                                  self.authority,self.actuator,self.peer,p+'battery.active_power_kw',p+'pcc.net_import_kw')

    def args(self,intent,value='3'):
        now=int(time.time()*1000);obs=self.bridge.fresh()
        grant={'command':{'intentId':intent,'runId':self.manifest['runId'],'assetId':'battery','operation':'dispatch_kw',
                         'value':value,'issuedAtMs':now,'expiresAtMs':now+900},
               'peerSHA256':self.peer,'collectorEpoch':obs['collectorEpoch'],'observationSequence':obs['sequence']}
        return {'grant':grant,'signature':signature(grant,self.authority)}

    def test_recovery_requires_new_read_and_never_reapplies(self):
        self.control.dispatch(self.args('one'),self.peer)
        applied=self.store.applied_receipt('one')
        self.store=DurablePlant(self.root,self.manifest,self.owner)
        self.journal=RecoveryJournal(self.store,CommandIntentStore)
        self.control=self.make_control()
        self.control.prepare_readback('one')
        with self.assertRaises(ValueError):self.control.confirm('one')
        self.bridge.collect();receipt=self.control.confirm('one')
        self.assertEqual(receipt['status'],'ACKNOWLEDGED_BY_BACNET_READBACK')
        self.assertEqual(self.store.applied_receipt('one'),applied)
        self.assertEqual(self.journal.lookup('one')['phase'],'ACKNOWLEDGED')

    def test_original_ack_does_not_block_a_distinct_next_intent(self):
        self.control.dispatch(self.args('one'),self.peer);self.bridge.collect();self.control.confirm('one')
        self.control.dispatch(self.args('two','0'),self.peer);self.bridge.collect();self.control.confirm('two')
        self.assertEqual(len(self.journal.rows()),2)
        self.assertTrue(all(r['phase']=='ACKNOWLEDGED' for r in self.journal.rows()))
        with self.assertRaises(Exception):self.control.dispatch(self.args('one'),self.peer)

    def test_unapplied_reservation_does_not_acquire_false_completion(self):
        with self.assertRaises(ValueError):self.control.dispatch(self.args('denied','99'),self.peer)
        self.assertIsNone(self.store.applied_receipt('denied'))
        self.control=self.make_control()
        with self.assertRaises(ValueError):self.control.prepare_readback('denied')
        self.assertEqual(self.journal.lookup('denied')['phase'],'PENDING')
        with self.assertRaises(ValueError):self.control.dispatch(self.args('next'),self.peer)

    def test_missing_intent_store_never_reseeds_on_reopen(self):
        args=self.args('prepared')
        obs=self.bridge.fresh();prefix=self.manifest['runId']+'.'
        self.journal.prepare(args['grant'],obs,{prefix+'battery.active_power_kw':'-3',prefix+'pcc.net_import_kw':'0'})
        self.control=self.make_control()
        self.assertIn('prepared',self.control.reconciliation_errors)
        with self.assertRaises(FileNotFoundError):self.control.prepare_readback('prepared')
        self.assertIsNone(self.store.applied_receipt('prepared'))


    def reserve_without_apply(self,intent='unapplied'):
        arguments=self.args(intent);grant=arguments['grant'];obs=self.bridge.fresh();prefix=self.manifest['runId']+'.'
        row=self.journal.prepare(grant,obs,{prefix+'battery.active_power_kw':'-3',prefix+'pcc.net_import_kw':'0'})
        folder=self.journal.root/__import__('hashlib').sha256(intent.encode()).hexdigest()
        ledger=CommandIntentStore.create(folder,row['scope']);ledger.reserve(grant)
        return arguments,ledger

    def resolution(self,intent):
        now=int(time.time()*1000)
        decision={**self.journal.reconciliation_snapshot(intent),'peerSHA256':self.peer,
                  'issuedAtMs':now,'expiresAtMs':now+30000,'reason':'Explicit test owner abandons verified unapplied reservation'}
        return {'decision':decision,'signature':signature(decision,self.authority)}

    def test_owner_resolution_permanently_fences_unapplied_command(self):
        args,ledger=self.reserve_without_apply();before=self.store.observe()
        result=self.control.abandon_unapplied(self.resolution('unapplied'),self.peer)
        self.assertEqual(result['status'],'ABANDONED_UNAPPLIED');self.assertFalse(result['acknowledged'])
        self.assertEqual(ledger.inspect()['state'],'PENDING');self.assertEqual(self.store.observe(),before)
        with self.assertRaisesRegex(ValueError,'permanently fenced'):
            self.store.dispatch(args['grant']['command'],signature(args['grant']['command'],self.actuator),self.actuator,int(time.time()*1000))
        with self.assertRaises(ValueError):self.control.dispatch(args,self.peer)
        self.control=self.make_control();self.bridge.collect()
        self.control.dispatch(self.args('distinct-next','0'),self.peer)
        self.bridge.collect();self.control.confirm('distinct-next')
        self.assertIsNone(self.store.applied_receipt('unapplied'))
        self.assertEqual(self.journal.lookup('unapplied')['phase'],'ABANDONED_UNAPPLIED')

    def test_owner_resolution_signature_scope_and_deadline_refusal(self):
        self.reserve_without_apply()
        for change in [{'ownerId':str(uuid.uuid4())},{'contextSHA256':'0'*64},{'peerSHA256':'2'*64},{'expiresAtMs':0}]:
            args=self.resolution('unapplied');args['decision'].update(change)
            args['signature']=signature(args['decision'],self.authority)
            with self.assertRaises(ValueError):self.control.abandon_unapplied(args,self.peer)
        args=self.resolution('unapplied');args['signature']='0'*64
        with self.assertRaises(ValueError):self.control.abandon_unapplied(args,self.peer)
        self.assertEqual(self.journal.lookup('unapplied')['phase'],'PENDING')

    def test_applied_effect_cannot_be_abandoned(self):
        self.control.dispatch(self.args('applied'),self.peer)
        with self.assertRaisesRegex(ValueError,'Applied effect'):self.resolution('applied')
        self.assertEqual(self.journal.lookup('applied')['phase'],'PENDING')

    def test_prepared_without_ledger_can_only_be_resolved_explicitly(self):
        args=self.args('prepared-only');obs=self.bridge.fresh()
        self.journal.prepare(args['grant'],obs,{})
        decision=self.resolution('prepared-only');self.assertEqual(decision['decision']['expectedLedgerState'],'NOT_CREATED')
        self.control.abandon_unapplied(decision,self.peer)
        self.assertEqual(self.journal.lookup('prepared-only')['phase'],'ABANDONED_UNAPPLIED')
        self.assertIsNone(self.store.applied_receipt('prepared-only'))

    def test_ack_before_service_finalize_recovers_without_redispatch(self):
        self.control.dispatch(self.args('ack-window'),self.peer);applied=self.store.applied_receipt('ack-window')
        self.bridge.collect()
        with patch.object(self.journal,'finalize',side_effect=RuntimeError('test crash after durable ACK')):
            with self.assertRaises(RuntimeError):self.control.confirm('ack-window')
        self.assertEqual(self.journal.lookup('ack-window')['phase'],'PENDING')
        self.control=self.make_control()
        self.assertEqual(self.journal.lookup('ack-window')['phase'],'ACKNOWLEDGED')
        self.assertEqual(self.store.applied_receipt('ack-window'),applied)

    def test_evidence_before_ack_requires_fresh_read_after_reopen(self):
        self.control.dispatch(self.args('evidence-window'),self.peer);applied=self.store.applied_receipt('evidence-window')
        self.bridge.collect()
        with patch.object(CommandIntentStore,'acknowledge',side_effect=RuntimeError('test crash before ACK')):
            with self.assertRaises(RuntimeError):self.control.confirm('evidence-window')
        self.assertIsNotNone(self.journal.lookup('evidence-window')['evidence'])
        self.control=self.make_control();self.control.prepare_readback('evidence-window')
        with self.assertRaises(ValueError):self.control.confirm('evidence-window')
        self.bridge.collect();self.control.confirm('evidence-window')
        self.assertEqual(self.store.applied_receipt('evidence-window'),applied)

    def abrupt_model_boundary(self,point):
        args,_=self.reserve_without_apply('process-boundary')
        code="""
import json,os,sys
from durable_plant import DurablePlant
from btm_simulator import signature
cfg=json.load(sys.stdin);store=DurablePlant(cfg['root'],cfg['manifest'],cfg['owner'])
if cfg['point']=='before-commit':
    save=store._save
    def terminate(db,plant,revision,now):
        save(db,plant,revision,now);os._exit(71)
    store._save=terminate
command=cfg['command'];store.dispatch(command,signature(command,b'b'*32),b'b'*32,command['issuedAtMs'])
os._exit(72)
"""
        cfg={'root':str(self.root),'manifest':self.manifest,'owner':self.owner,'point':point,'command':args['grant']['command']}
        child=subprocess.run([sys.executable,'-c',code],cwd=Path(__file__).parent,input=json.dumps(cfg),text=True,timeout=10)
        self.assertEqual(child.returncode,71 if point=='before-commit' else 72)
        self.store=DurablePlant(self.root,self.manifest,self.owner)
        self.journal=RecoveryJournal(self.store,CommandIntentStore);self.control=self.make_control()

    def test_process_exit_before_model_commit_rolls_back_without_retry(self):
        self.abrupt_model_boundary('before-commit')
        self.assertIsNone(self.store.applied_receipt('process-boundary'))
        with self.assertRaises(ValueError):self.control.prepare_readback('process-boundary')
        self.control.abandon_unapplied(self.resolution('process-boundary'),self.peer)
        self.assertEqual(self.journal.lookup('process-boundary')['phase'],'ABANDONED_UNAPPLIED')

    def test_process_exit_after_model_commit_recovers_by_new_read(self):
        self.abrupt_model_boundary('after-commit');applied=self.store.applied_receipt('process-boundary')
        self.assertIsNotNone(applied);self.control.prepare_readback('process-boundary')
        with self.assertRaises(ValueError):self.control.confirm('process-boundary')
        self.publish();self.bridge.collect();self.control.confirm('process-boundary')
        self.assertEqual(self.store.applied_receipt('process-boundary'),applied)


if __name__=='__main__':unittest.main()
