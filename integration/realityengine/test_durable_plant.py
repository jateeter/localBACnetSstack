from copy import deepcopy
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid
from btm_simulator import signature
from durable_plant import DurablePlant


class DurablePlantTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'plant'
        self.manifest=json.loads((Path(__file__).parent/'two-device-manifest.json').read_text())
        self.owner=str(uuid.uuid4());self.now=[100]
        self.store=DurablePlant(self.root,self.manifest,self.owner,create=True,clock_ms=lambda:self.now[0])
        self.key=b'x'*32
        self.command={'intentId':'one','runId':self.manifest['runId'],'assetId':'battery','operation':'dispatch_kw',
                      'value':'3','issuedAtMs':0,'expiresAtMs':1000}

    def test_committed_state_and_receipt_survive_reopen(self):
        self.store.step(100)
        self.store.dispatch(self.command,signature(self.command,self.key),self.key,100)
        self.store.step(100)
        old=self.store.observe()
        recovered=DurablePlant(self.root,self.manifest,self.owner,clock_ms=lambda:self.now[0])
        self.assertEqual(recovered.observe(),old)
        self.assertEqual(Decimal(next(p['value'] for p in old['points'] if p['assetId']=='pcc' and p['property']=='net_import_kw')),0)
        self.assertEqual(recovered.applied_receipt('one')['command'],self.command)

    def test_replay_does_not_advance_model_or_reapply(self):
        self.store.dispatch(self.command,signature(self.command,self.key),self.key,100)
        previous=self.store.observe()
        receipt=self.store.dispatch(self.command,signature(self.command,self.key),self.key,100)
        self.assertTrue(receipt['replayed'])
        self.assertEqual(self.store.observe(),previous)
        changed={**self.command,'value':'2'}
        with self.assertRaises(ValueError):self.store.dispatch(changed,signature(changed,self.key),self.key,100)
        self.assertEqual(self.store.observe(),previous)

    def test_refusal_has_no_committed_effect_or_applied_receipt(self):
        before=self.store.observe();bad={**self.command,'value':'99'}
        with self.assertRaises(ValueError):self.store.dispatch(bad,signature(bad,self.key),self.key,100)
        self.assertEqual(self.store.observe(),before)
        self.assertIsNone(self.store.applied_receipt('one'))

    def test_busy_store_fails_without_retry_or_effect(self):
        other=sqlite3.connect(self.store.path);self.addCleanup(other.close)
        other.execute('BEGIN IMMEDIATE')
        with self.assertRaises(sqlite3.OperationalError):self.store.step(100)
        other.rollback()
        self.assertEqual(self.store.observe()['stateRevision'],0)

    def test_owner_or_manifest_change_refused(self):
        with self.assertRaises(ValueError):DurablePlant(self.root,self.manifest,str(uuid.uuid4()),clock_ms=lambda:100)
        changed=deepcopy(self.manifest);changed['ttlMs']=4000
        with self.assertRaises(ValueError):DurablePlant(self.root,changed,self.owner,clock_ms=lambda:100)

    def test_clock_rollback_refused(self):
        self.now[0]=200;self.store.step(100);self.now[0]=199
        with self.assertRaises(ValueError):self.store.observe()

    def test_corrupt_snapshot_and_receipt_refused(self):
        self.store.dispatch(self.command,signature(self.command,self.key),self.key,100)
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute("UPDATE applied SET receipt='{}'");db.commit()
        with self.assertRaises(ValueError):self.store.applied_receipt('one')
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute("UPDATE state SET value='{}'");db.commit()
        with self.assertRaises(ValueError):self.store.observe()

    def test_changed_journal_mode_refuses_without_automatic_reconfiguration(self):
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode=DELETE').fetchone()[0],'delete')
        with self.assertRaises(ValueError):self.store.observe()
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0],'delete')

    def test_missing_database_is_not_reseeded(self):
        missing=Path(self.temp.name)/'missing';missing.mkdir(mode=0o700)
        with self.assertRaises(FileNotFoundError):DurablePlant(missing,self.manifest,self.owner,clock_ms=lambda:100)
        self.assertFalse((missing/'plant.sqlite3').exists())


if __name__=='__main__':unittest.main()
