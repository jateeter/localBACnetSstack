"""Recovery checks use the actual domain intent fence and simulated state store."""
from decimal import Decimal
import json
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


if __name__=='__main__':unittest.main()
