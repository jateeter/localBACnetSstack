"""Explicit multi-device synthetic BACnet provisioning and owned Source fleet.

The manifest declares every device/object/engineering/Source identity; no cell or
class semantics are inferred from an object number or a generic Analog Input.
"""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import re
import threading
import time
import uuid
from btm_simulator import Plant, canonical, number
from source_control import POINT_UNITS, SourceBridge

NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')


def _validate_manifest(value):
    value = deepcopy(value)
    if (set(value) != {'schemaVersion', 'kind', 'runId', 'syntheticOnly', 'domainAdmission',
                       'vectorDimension', 'ttlMs', 'maxReadMs', 'stepMs', 'hub', 'devices', 'plant'}
            or value['schemaVersion'] != '1.0.0'
            or value['kind'] != 'SYNTHETIC_BACNET_PROVIDER_MANIFEST'
            or value['syntheticOnly'] is not True or value['domainAdmission'] is not False
            or not NAME.fullmatch(value['runId'])
            or type(value['vectorDimension']) is not int or not 1 <= value['vectorDimension'] <= 131072
            or type(value['ttlMs']) is not int or not 100 <= value['ttlMs'] <= 5000
            or type(value['maxReadMs']) is not int or not 1 <= value['maxReadMs'] <= 25000
            or type(value['stepMs']) is not int or not 1 <= value['stepMs'] <= 60000):
        raise ValueError('Bounded explicit synthetic manifest required')
    if set(value['hub']) != {'deviceInstance', 'peerName'}:
        raise ValueError('Explicit hub identity required')
    devices = value['devices']
    if not isinstance(devices, list) or not 1 <= len(devices) <= 16:
        raise ValueError('Bounded independent device inventory required')
    plant = Plant(value['plant'])
    if plant.profile['runId'] != value['runId']:
        raise ValueError('Plant and observation run scope differ')
    # Establish which actual model properties exist; an unimplemented class
    # cannot gain coverage by listing a made-up point in the manifest.
    points = plant.step(value['stepMs'])['points']
    available = {(p['assetId'], p['property']): p['unit'] for p in points}
    identities, peers, names, cells, source_ids, semantics = set(), set(), set(), set(), set(), set()
    for device in [value['hub'], *devices]:
        ident, peer = device['deviceInstance'], device['peerName']
        if (type(ident) is not int or not 0 <= ident < 4194303 or ident in identities
                or not isinstance(peer, str) or not NAME.fullmatch(peer) or peer in peers):
            raise ValueError('Unique bounded BACnet and certificate identities required')
        identities.add(ident); peers.add(peer)
    for device in devices:
        if set(device) != {'id', 'deviceInstance', 'peerName', 'points'} or not NAME.fullmatch(device['id']) or device['id'] in names:
            raise ValueError('Unique explicit asset-device identity required')
        names.add(device['id'])
        if not isinstance(device['points'], list) or not 1 <= len(device['points']) <= 32:
            raise ValueError('Bounded device point inventory required')
        objects = set()
        for point in device['points']:
            if set(point) != {'instance', 'assetId', 'property', 'unit', 'sourceId', 'offset', 'scale', 'bias'}:
                raise ValueError('Exact semantic/engineering/Source mapping required')
            semantic = (point['assetId'], point['property'])
            if (type(point['instance']) is not int or not 0 <= point['instance'] < 4194303
                    or point['instance'] in objects or semantic in semantics
                    or available.get(semantic) != point['unit'] or point['unit'] not in POINT_UNITS
                    or type(point['offset']) is not int or not 0 <= point['offset'] < value['vectorDimension']
                    or point['offset'] in cells or point['sourceId'] in source_ids
                    or not isinstance(point['sourceId'], str)
                    or not re.fullmatch(r'[A-Za-z0-9_.-]{1,160}', point['sourceId'])
                    or not point['sourceId'].startswith(value['runId']+'.')
                    or number(point['scale']) <= 0):
                raise ValueError('Duplicate, unimplemented, unscoped or overlapping point mapping')
            number(point['bias'])
            objects.add(point['instance']); semantics.add(semantic)
            source_ids.add(point['sourceId']); cells.add(point['offset'])
    return value


def validate_manifest(value):
    try:
        return _validate_manifest(value)
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError('Malformed explicit BACnet manifest') from error


def manifest_sha256(manifest):
    return hashlib.sha256(canonical(validate_manifest(manifest))).hexdigest()


def source_mapping(manifest, device):
    return {'kind': 'TEST_ONLY_EXPLICIT_BACNET_SOURCE_ALLOCATION',
            'syntheticOnly': True, 'domainAdmission': False,
            'deviceInstance': device['deviceInstance'], 'vectorDimension': manifest['vectorDimension'],
            'ttlMs': manifest['ttlMs'], 'maxReadMs': manifest['maxReadMs'],
            'points': [{'sourceId': p['sourceId'], 'objectType': 0, 'instance': p['instance'],
                        'property': 85, 'unit': p['unit'], 'bacnetUnits': POINT_UNITS[p['unit']][1],
                        'offset': p['offset'], 'scale': p['scale'], 'bias': p['bias']}
                       for p in device['points']]}


def device_rows(manifest, device, snapshot):
    if snapshot['runId'] != manifest['runId']:
        raise ValueError('Plant snapshot scope differs')
    points = {(p['assetId'], p['property']): p for p in snapshot['points']}
    result = []
    for row in device['points']:
        point = points[(row['assetId'], row['property'])]
        if point['unit'] != row['unit'] or point['synthetic'] is not True:
            raise ValueError('Plant engineering identity differs')
        raw = number(point['value'])
        healthy = point['quality'] == 'GOOD_SYNTHETIC'
        # Snapshot files are local process handoff, never a network fallback.
        result.append(f"{row['instance']},{POINT_UNITS[row['unit']][0]},{raw},{0 if healthy else 1},{row['sourceId']}\n")
    return ''.join(result)


class SourceFleet:
    def __init__(self, manifest, readers, pe, enrollment=None):
        self.manifest = validate_manifest(manifest)
        if set(readers) != {d['id'] for d in self.manifest['devices']}:
            raise ValueError('An explicit reader for every device is required')
        self.bridges = {d['id']: SourceBridge(source_mapping(self.manifest, d), readers[d['id']], pe, enrollment)
                        for d in self.manifest['devices']}
        self.lock = threading.RLock(); self.latest = None
        self.sequence = 0; self.epoch = str(uuid.uuid4())

    def provision(self):
        with self.lock:
            try:
                for bridge in self.bridges.values(): bridge.provision()
            except BaseException:
                self.invalidate()
                raise

    def invalidate(self):
        with self.lock:
            self.latest = None
            failed = []
            for name, bridge in self.bridges.items():
                try: bridge.invalidate()
                except Exception: failed.append(name)
            if failed: raise ValueError('Fleet invalidation requires reconciliation')

    def collect(self):
        with self.lock:
            try:
                # Independent devices read concurrently within a bounded pool.
                # Join every worker before fail-closed invalidation: no worker
                # may reactivate a Source after a failed fleet returns.
                with ThreadPoolExecutor(max_workers=len(self.bridges)) as pool:
                    futures={name:pool.submit(bridge.collect) for name,bridge in self.bridges.items()}
                    observations={name:future.result() for name,future in futures.items()}
                # Device reads and PE deliveries are separate transactions. A
                # fleet never advertises a qualified batch with an expired member.
                for bridge in self.bridges.values(): bridge.fresh()
                self.sequence += 1
                self.latest = {'sequence': self.sequence, 'collectorEpoch': self.epoch,
                               'receivedAtMs': int(time.time()*1000),
                               'completedMonotonic': min(o['completedMonotonic'] for o in observations.values()),
                               'readStartedMonotonic': min(o['readStartedMonotonic'] for o in observations.values()),
                               'values': {k: v for o in observations.values() for k, v in o['values'].items()},
                               'normalizedValues': {k: v for o in observations.values() for k, v in o['normalizedValues'].items()},
                               'deviceObservations': observations, 'quality': 'GOOD_SYNTHETIC',
                               'clockBasis': 'COLLECTOR_RECEIPT_NOT_DEVICE_EVENT_TIME', 'synthetic': True}
                return deepcopy(self.latest)
            except BaseException:
                self.invalidate(); raise

    def fresh(self):
        with self.lock:
            if self.latest is None: raise ValueError('Qualified complete device fleet required')
            for bridge in self.bridges.values(): bridge.fresh()
            return deepcopy(self.latest)

    def retire(self):
        with self.lock:
            self.invalidate()
            failures = []
            for name, bridge in self.bridges.items():
                try: bridge.retire()
                except Exception: failures.append(name)
            if failures: raise ValueError('Owned fleet retirement incomplete')
