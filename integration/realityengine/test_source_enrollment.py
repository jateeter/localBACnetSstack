from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
import uuid
from durable_plant import DurablePlant
from provisioning import SourceFleet
from source_enrollment import SourceEnrollment
from test_source_control import PE


class EnrollmentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.manifest=json.loads((Path(__file__).parent/'two-device-manifest.json').read_text())
        self.owner=str(uuid.uuid4());self.root=Path(self.temp.name)/'model'
        self.store=DurablePlant(self.root,self.manifest,self.owner,create=True);self.store.step(100)
        self.enrollment=SourceEnrollment(self.store,'1'*64,create=True);self.pe=PE()

    def fleet(self,enrollment=None):
        def reader(device,points):
            return {p['instance']:{'value':'0.5' if p['unit']=='1' else '2','units':p['bacnetUnits'],
                    'reliability':'no-fault-detected','outOfService':False} for p in points}
        return SourceFleet(self.manifest,{d['id']:reader for d in self.manifest['devices']},self.pe,
                           enrollment if enrollment is not None else self.enrollment)

    def test_recorded_sources_recover_inactive_and_require_new_read(self):
        original=self.fleet();original.provision();old=original.collect()
        restored=SourceEnrollment(DurablePlant(self.root,self.manifest,self.owner),'1'*64)
        recovered=self.fleet(restored);recovered.provision()
        self.assertTrue(all(not s['active'] for s in self.pe.sources.values()))
        with self.assertRaises(ValueError):recovered.fresh()
        fresh=recovered.collect();self.assertNotEqual(fresh['collectorEpoch'],old['collectorEpoch'])
        recovered.retire();self.assertEqual(self.pe.sources,{})

    def test_matching_name_without_enrollment_is_not_ownership(self):
        fleet=self.fleet();bridge=next(iter(fleet.bridges.values()));row=bridge.mapping['points'][0]
        source={'id':row['sourceId'],'sensorId':row['sourceId'],'name':'bacnet:'+row['sourceId']+':owner:'+self.owner,
                'type':'sensor','origin':'bacnet','active':False,'ttlMs':self.manifest['ttlMs'],
                'region':{'offset':row['offset'],'length':1}}
        self.pe.sources[source['id']]=source
        with self.assertRaises(ValueError):fleet.provision()
        self.assertEqual(len(self.enrollment.entries()),0)
        self.assertEqual(self.pe.sources[source['id']],source)

    def test_changed_source_or_pe_identity_fails_closed(self):
        self.fleet().provision()
        with self.assertRaises(ValueError):SourceEnrollment(self.store,'2'*64)
        ident=next(iter(self.pe.sources));self.pe.sources[ident]['origin']='foreign'
        with self.assertRaises(ValueError):self.fleet().provision()
        self.assertEqual(self.pe.sources[ident]['origin'],'foreign')

    def test_foreign_overlapping_source_preserved_during_recovery(self):
        self.fleet().provision()
        self.pe.sources['foreign']={'id':'foreign','active':True,'region':{'offset':0,'length':1}}
        with self.assertRaises(ValueError):self.fleet().provision()
        self.assertTrue(self.pe.sources['foreign']['active'])


if __name__=='__main__':unittest.main()
