from copy import deepcopy
import json
from pathlib import Path
from decimal import Decimal
import unittest
import threading
import time
from provisioning import validate_manifest, manifest_sha256, source_mapping, device_rows, SourceFleet
from btm_simulator import Plant
from test_source_control import PE

ROOT = Path(__file__).resolve().parent


class ProvisioningTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((ROOT/'two-device-manifest.json').read_text())

    def test_explicit_two_device_mapping_and_mixed_units(self):
        x = validate_manifest(self.manifest)
        self.assertEqual(len(x['devices']), 2)
        self.assertEqual(source_mapping(x, x['devices'][1])['points'][-1]['bacnetUnits'], 'no-units')
        self.assertEqual(manifest_sha256(x), manifest_sha256(deepcopy(x)))
        snapshot = Plant(x['plant']).step(100)
        soc = device_rows(x, x['devices'][1], snapshot).splitlines()[-1].split(',')
        self.assertEqual((soc[1], Decimal(soc[2]), soc[3]), ('95', Decimal('.5'), '0'))

    def test_duplicate_device_peer_source_cell_or_semantic_refused(self):
        mutations = [
            lambda x: x['devices'][1].update(deviceInstance=x['devices'][0]['deviceInstance']),
            lambda x: x['devices'][1].update(peerName=x['devices'][0]['peerName']),
            lambda x: x['devices'][1]['points'][0].update(offset=0),
            lambda x: x['devices'][1]['points'][0].update(sourceId=x['devices'][0]['points'][0]['sourceId']),
            lambda x: x['devices'][1]['points'][0].update(assetId='pcc', property='net_import_kw'),
        ]
        for mutation in mutations:
            x = deepcopy(self.manifest); mutation(x)
            with self.subTest(x=x), self.assertRaises(ValueError): validate_manifest(x)

    def test_unknown_model_property_unit_or_source_scope_refused(self):
        for patch in ({'property':'not-modeled'}, {'unit':'invented'}, {'sourceId':'foreign.source'}):
            x=deepcopy(self.manifest); x['devices'][0]['points'][0].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError): validate_manifest(x)

    def test_malformed_manifest_is_rejected(self):
        for value in (None, [], {}, {'kind':'bad'}, {**self.manifest,'runId':None}):
            with self.subTest(value=value), self.assertRaises(ValueError): validate_manifest(value)

    def test_fleet_failure_invalidates_all_members_and_preserves_foreign_source(self):
        pe = PE(); pe.sources['foreign']={'id':'foreign','region':{'offset':15,'length':1},'active':True}
        failed = [False]
        def reader(device, points):
            if failed[0] and device == self.manifest['devices'][1]['deviceInstance']: raise OSError('named member fault')
            return {p['instance']:{'value':'0.5' if p['unit']=='1' else '2',
                    'units':p['bacnetUnits'],'reliability':'no-fault-detected','outOfService':False} for p in points}
        fleet=SourceFleet(self.manifest,{d['id']:reader for d in self.manifest['devices']},pe)
        fleet.provision(); receipt=fleet.collect()
        self.assertEqual(len(receipt['values']),5)
        self.assertEqual(len(fleet.fresh()['deviceObservations']),2)
        failed[0]=True
        with self.assertRaises(OSError): fleet.collect()
        self.assertIsNone(fleet.latest)
        self.assertTrue(all(not s['active'] for k,s in pe.sources.items() if k!='foreign'))
        fleet.retire(); self.assertEqual(set(pe.sources),{'foreign'})
        self.assertTrue(pe.sources['foreign']['active'])

    def test_partial_provisioning_only_retires_owned_sources(self):
        pe=PE(); pe.sources['foreign']={'id':'foreign','region':{'offset':2,'length':1},'active':True}
        fleet=SourceFleet(self.manifest,{d['id']:lambda *args:{} for d in self.manifest['devices']},pe)
        with self.assertRaises(ValueError): fleet.provision()
        fleet.retire();self.assertEqual(set(pe.sources),{'foreign'})

    def test_independent_device_collection_is_concurrent_and_failure_joins_before_invalidation(self):
        pe=PE();barrier=threading.Barrier(2);finished=threading.Event();failed=[False]
        def reader(device,points):
            barrier.wait(timeout=2)
            if device==self.manifest['devices'][0]['deviceInstance'] and failed[0]:raise OSError('member failure')
            if failed[0]:time.sleep(.02);finished.set()
            return {p['instance']:{'value':'0.5' if p['unit']=='1' else '2','units':p['bacnetUnits'],'reliability':'no-fault-detected','outOfService':False} for p in points}
        fleet=SourceFleet(self.manifest,{d['id']:reader for d in self.manifest['devices']},pe);fleet.provision();fleet.collect()
        failed[0]=True
        with self.assertRaises(OSError):fleet.collect()
        self.assertTrue(finished.is_set());self.assertIsNone(fleet.latest)
        self.assertTrue(all(not s['active'] for s in pe.sources.values()))

    def test_unqualified_snapshot_becomes_bad_bacnet_quality(self):
        x=validate_manifest(self.manifest);p=Plant(x['plant']);s=p.step(100)
        s['points'][0]['quality']='UNQUALIFIED_ISLAND_BALANCE'
        rows=device_rows(x,x['devices'][0],s)
        self.assertIn(',1,synthetic.bacnet.facility.pcc.net_import_kw',rows)


if __name__=='__main__': unittest.main()
