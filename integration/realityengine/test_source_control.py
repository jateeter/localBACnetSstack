"""Fail-closed Source behavior; actual native PE and SC verification lives in CI."""
from copy import deepcopy
import time
import unittest
from source_control import SourceBridge


class PE:
    def __init__(self): self.sources = {}; self.fail_sensor = None
    def __call__(self, method, path, body=None):
        ident = path.split('/')[-1]
        if method == 'GET': return {'sources': list(self.sources.values())}
        if path == '/api/sources' and method == 'POST':
            self.sources[body['id']] = deepcopy(body)
            return {'source': self.sources[body['id']]}
        if path.startswith('/api/sensors/'):
            if ident == self.fail_sensor: raise OSError('simulated uncertain delivery')
            self.sources[ident]['lastValue'] = body['values']
            self.sources[ident]['active'] = True
        elif method == 'PATCH':
            self.sources[ident].update(body)
            return {'source': self.sources[ident]}
        elif method == 'DELETE': del self.sources[ident]
        return {'success': True}


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.mapping = {'kind': 'TEST_ONLY_EXPLICIT_BACNET_SOURCE_ALLOCATION',
                        'syntheticOnly': True, 'domainAdmission': False,
                        'vectorDimension': 4, 'ttlMs': 1000, 'maxReadMs': 1000,
                        'deviceInstance': 3, 'points': []}
        self.data = {}
        for n in (1, 2):
            self.mapping['points'].append({'sourceId': 'fixture.'+str(n), 'offset': n-1,
                'objectType': 0, 'instance': n, 'property': 85, 'unit': 'kW',
                'bacnetUnits': 'kilowatts', 'scale': '.05', 'bias': '.5'})
            self.data[n] = {'value': '-2', 'units': 'kilowatts',
                            'reliability': 'no-fault-detected', 'outOfService': False}
        self.pe = PE()
        self.bridge = SourceBridge(self.mapping, lambda *a: deepcopy(self.data), self.pe)

    def test_negative_kw_preserved_and_normalized(self):
        self.bridge.provision(); result = self.bridge.collect()
        self.assertEqual(result['values']['fixture.1'], '-2')
        self.assertEqual(self.pe.sources['fixture.1']['lastValue'], [.4])
        self.assertEqual(result['clockBasis'], 'COLLECTOR_RECEIPT_NOT_DEVICE_EVENT_TIME')

    def test_collect_cannot_adopt_unprovisioned_sources(self):
        with self.assertRaises(ValueError): self.bridge.collect()
        self.assertEqual(self.pe.sources, {})

    def test_bad_quality_invalidates_whole_batch(self):
        self.bridge.provision(); self.bridge.collect()
        self.data[2]['reliability'] = 'communication-failure'
        with self.assertRaises(ValueError): self.bridge.collect()
        self.assertTrue(all(not s['active'] for s in self.pe.sources.values()))
        self.assertIsNone(self.bridge.latest)

    def test_wrong_units_and_out_of_service(self):
        for field, value in [('units', 'watts'), ('outOfService', True)]:
            with self.subTest(field=field):
                self.setUp(); self.bridge.provision(); self.data[1][field] = value
                with self.assertRaises(ValueError): self.bridge.collect()

    def test_missing_duplicate_unknown_point_rejected(self):
        self.bridge.provision(); self.data[3] = self.data.pop(2)
        with self.assertRaises(ValueError): self.bridge.collect()

    def test_nan_and_normalization_overflow_refused(self):
        for value in ('NaN', 'Infinity', '99'):
            with self.subTest(value=value):
                self.setUp(); self.bridge.provision(); self.data[1]['value'] = value
                with self.assertRaises(ValueError): self.bridge.collect()
                self.assertTrue(all(not s['active'] for s in self.pe.sources.values()))

    def test_partial_delivery_invalidates_all_without_retry(self):
        self.bridge.provision(); self.pe.fail_sensor = 'fixture.2'
        with self.assertRaises(OSError): self.bridge.collect()
        self.assertTrue(all(not s['active'] for s in self.pe.sources.values()))

    def test_overlap_existing_identity_and_cell_refused(self):
        self.pe.sources['foreign'] = {'id': 'foreign', 'region': {'offset': 0, 'length': 1}}
        with self.assertRaises(ValueError): self.bridge.provision()
        self.assertEqual(set(self.pe.sources), {'foreign'})

    def test_mapping_overlap_refused(self):
        self.mapping['points'][1]['offset'] = 0
        with self.assertRaises(ValueError): SourceBridge(self.mapping, None, None)

    def test_receipt_expiry_and_retirement(self):
        self.bridge.provision(); self.bridge.collect()
        self.bridge.latest['completedMonotonic'] = time.monotonic()-2
        with self.assertRaises(ValueError): self.bridge.fresh()
        self.bridge.retire(); self.assertEqual(self.pe.sources, {})

    def test_changed_native_source_refuses_control_freshness(self):
        self.bridge.provision(); self.bridge.collect()
        self.pe.sources['fixture.1']['region']['offset'] = 3
        with self.assertRaises(ValueError): self.bridge.fresh()


if __name__ == '__main__': unittest.main()
