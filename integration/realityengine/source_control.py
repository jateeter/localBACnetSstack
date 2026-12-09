"""Explicit BACnet Sources and single-use TEST_ONLY governed readback integration.

No allocation is inferred from BACnet object numbers. The caller supplies an
owned allocation, PE transport, actual SC reader and durable CommandIntentStore.
This reduced-order control does not grant field or domain operating authority.
"""
from copy import deepcopy
from decimal import Decimal
import hmac
import json
import math
import re
import threading
import time
import uuid
from btm_simulator import canonical, number, signature

POINT_UNITS = {
    'kW': (48, 'kilowatts'), 'kWh': (19, 'kilowatt-hours'),
    '1': (95, 'no-units'), 'degC': (62, 'degrees-celsius'),
    's': (73, 'seconds'),
}

class SourceBridge:
    def __init__(self, mapping, reader, pe, enrollment=None):
        self.mapping = deepcopy(mapping)
        self.reader, self.pe = reader, pe
        self.sequence = 0
        self.epoch = str(uuid.uuid4())
        self.latest = None
        self.lock = threading.RLock()
        self.owned = []
        self.enrollment = enrollment
        if (mapping.get('kind') != 'TEST_ONLY_EXPLICIT_BACNET_SOURCE_ALLOCATION'
                or mapping.get('syntheticOnly') is not True
                or mapping.get('domainAdmission') is not False):
            raise ValueError('Explicit isolated synthetic allocation required')
        rows = mapping['points']
        if not 1 <= len(rows) <= 32:
            raise ValueError('Bounded mapping required')
        ids, cells, objects = set(), set(), set()
        for row in rows:
            ident = row['sourceId']
            if (not re.fullmatch(r'[A-Za-z0-9_.-]{1,160}', ident)
                    or ident in ids or row['offset'] in cells
                    or row['instance'] in objects
                    or type(row['offset']) is not int
                    or not 0 <= row['offset'] < mapping['vectorDimension']
                    or row['objectType'] != 0 or row['property'] != 85
                    or row['unit'] not in POINT_UNITS
                    or row['bacnetUnits'] != POINT_UNITS[row['unit']][1]
                    or not 100 <= mapping['ttlMs'] <= 5000):
                raise ValueError('Invalid or overlapping explicit point mapping')
            if number(row['scale']) <= 0:
                raise ValueError('Positive explicit normalization scale required')
            number(row['bias'])
            ids.add(ident); cells.add(row['offset']); objects.add(row['instance'])

    def provision(self):
        with self.lock:
            if self.owned:
                raise ValueError('Live Source ownership cannot be provisioned twice')
            existing = self.pe('GET', '/api/sources')['sources']
            known = {s['id']: s for s in existing}
            desired = []
            for row in self.mapping['points']:
                source = {'id': row['sourceId'], 'sensorId': row['sourceId'],
                          'name': 'bacnet:' + row['sourceId'], 'type': 'sensor',
                          'origin': 'bacnet', 'active': False, 'ttlMs': self.mapping['ttlMs'],
                          'region': {'offset': row['offset'], 'length': 1}}
                if self.enrollment is not None:
                    source = self.enrollment.configuration(source)
                if source['id'] in known:
                    if self.enrollment is None:
                        raise ValueError('Existing Source identity cannot be adopted')
                    self.enrollment.authorize_recovery(source, known[source['id']])
                desired.append(source)
            recovered = {s['id'] for s in desired if s['id'] in known}
            occupied = {i for s in existing for i in range(s['region']['offset'],
                        s['region']['offset'] + s['region']['length']) if s['id'] not in recovered}
            if occupied & {r['offset'] for r in self.mapping['points']}:
                raise ValueError('Allocated Source cells are already occupied')
            try:
                for source in desired:
                    if self.enrollment is not None:
                        self.enrollment.prepare(source)
                    if source['id'] in recovered:
                        actual = self.pe('PATCH', '/api/sources/' + source['id'], {'active': False})['source']
                    else:
                        actual = self.pe('POST', '/api/sources', source)['source']
                    # An ambiguous transport failure is not retried or adopted.
                    self.owned.append(source['id'])
                    if (actual['id'] != source['id'] or actual['active'] is not False
                            or actual['region'] != source['region']):
                        raise ValueError('PE Source provisioning differs')
                    if self.enrollment is not None:
                        self.enrollment.confirm(source, actual)
            except BaseException:
                self.invalidate()
                raise

    def invalidate(self):
        self.latest = None
        errors = []
        for ident in self.owned:
            try:
                self.pe('PATCH', '/api/sources/' + ident, {'active': False})
            except Exception:
                errors.append(ident)
        if errors:
            raise ValueError('Source invalidation requires reconciliation')

    def collect(self):
        with self.lock:
            started = time.monotonic()
            try:
                if set(self.owned) != {r['sourceId'] for r in self.mapping['points']}:
                    raise ValueError('Every mapped Source must be explicitly provisioned')
                data = self.reader(self.mapping['deviceInstance'], self.mapping['points'])
                if set(data) != {r['instance'] for r in self.mapping['points']}:
                    raise ValueError('Missing/unknown BACnet points')
                values, normalized = {}, {}
                for row in self.mapping['points']:
                    point = data[row['instance']]
                    if (set(point) != {'value', 'units', 'reliability', 'outOfService'}
                            or point['units'] != row['bacnetUnits']
                            or point['reliability'] != 'no-fault-detected'
                            or point['outOfService'] is not False):
                        raise ValueError('BACnet quality or engineering units rejected')
                    raw = number(point['value'])
                    value = raw * number(row['scale']) + number(row['bias'])
                    if not math.isfinite(float(value)) or not 0 <= value <= 1:
                        raise ValueError('Explicit PE normalization envelope exceeded')
                    values[row['sourceId']] = str(raw)
                    normalized[row['sourceId']] = str(value)
                if time.monotonic() - started > self.mapping['maxReadMs'] / 1000:
                    raise ValueError('BACnet read freshness window exceeded')
                # Validate the complete batch before any Source update. A failed
                # partial delivery invalidates every owned Source, never zeros it.
                for ident, value in normalized.items():
                    self.pe('POST', '/api/sensors/' + ident, {'values': [float(value)]})
                self.sequence += 1
                self.latest = {'sequence': self.sequence, 'receivedAtMs': int(time.time()*1000),
                               'collectorEpoch': self.epoch,
                               'clockBasis': 'COLLECTOR_RECEIPT_NOT_DEVICE_EVENT_TIME',
                               'completedMonotonic': time.monotonic(),
                               'readStartedMonotonic': started, 'values': values,
                               'normalizedValues': normalized,
                               'quality': 'GOOD_SYNTHETIC', 'synthetic': True}
                return deepcopy(self.latest)
            except BaseException:
                self.invalidate()
                raise

    def fresh(self):
        if (not self.latest or time.monotonic() - self.latest['completedMonotonic']
                >= self.mapping['ttlMs']/1000):
            raise ValueError('Fresh qualified BACnet observation required')
        sources = {s['id']: s for s in self.pe('GET', '/api/sources')['sources']}
        for row in self.mapping['points']:
            source = sources.get(row['sourceId'])
            if (not source or source.get('active') is not True
                    or source.get('sensorId') != row['sourceId']
                    or source.get('origin') != 'bacnet'
                    or source.get('ttlMs') != self.mapping['ttlMs']
                    or source.get('region') != {'offset': row['offset'], 'length': 1}
                    or source.get('lastValue') != [float(self.latest['normalizedValues'][row['sourceId']])]):
                raise ValueError('Native PE Source ownership or value changed')
        return deepcopy(self.latest)

    def retire(self):
        with self.lock:
            self.invalidate()
            for ident in list(self.owned):
                self.pe('DELETE', '/api/sources/' + ident)
                self.owned.remove(ident)


class ReadbackControl:
    """Single durable intent, separately signed owner grant, independent readback.

    The agent supplies no signing key and cannot choose readback expectations.
    Startup with an existing PENDING intent requires inspection/reconciliation;
    delivery and uncertain completion never trigger automatic actuation retries.
    """
    def __init__(self, bridge, plant, plant_lock, publish, ledger, authority_key,
                 actuator_key, run_id, peer_sha256, battery_source, pcc_source, recovery=None, policy=None):
        if len(authority_key) < 32 or len(actuator_key) < 32:
            raise ValueError('Separate pinned authority and actuator keys required')
        if authority_key == actuator_key:
            raise ValueError('Owner authority and actuator keys must differ')
        self.bridge, self.plant, self.plant_lock = bridge, plant, plant_lock
        self.publish, self.ledger = publish, ledger
        self.authority_key, self.actuator_key = authority_key, actuator_key
        self.run_id, self.peer = run_id, peer_sha256
        self.battery_source, self.pcc_source = battery_source, pcc_source
        self.lock = threading.RLock()
        self.pending = None
        self.recovery = recovery
        self.policy = policy

    def describe_capabilities(self):
        return self.policy.describe() if self.policy is not None else {'profile':'STORAGE_LEGACY','domainAdmission':False}

    def dispatch(self, arguments, peer_sha256):
        with self.lock, self.bridge.lock:
            if set(arguments) != {'grant', 'signature'}:
                raise ValueError('Exact signed grant required')
            grant = arguments['grant']
            if (set(grant) != {'command', 'peerSHA256', 'observationSequence', 'collectorEpoch'}
                    or peer_sha256 != self.peer or grant['peerSHA256'] != self.peer
                    or not hmac.compare_digest(signature(grant, self.authority_key), arguments['signature'])):
                raise ValueError('Owner signature or peer scope rejected')
            observation = self.bridge.fresh()
            if (grant['observationSequence'] != observation['sequence']
                    or grant['collectorEpoch'] != observation['collectorEpoch']):
                raise ValueError('Observation revision changed')
            command = grant['command']
            if command.get('runId') != self.run_id:raise ValueError('Run capability scope rejected')
            if self.policy is not None:
                expected=self.policy.expectations(command,observation)
            else:
                if command.get('assetId')!='battery' or command.get('operation')!='dispatch_kw':
                    raise ValueError('Synthetic storage capability scope rejected')
                requested=number(command['value'])
                expected={self.battery_source:-requested,
                          self.pcc_source:number(observation['values'][self.pcc_source])-number(observation['values'][self.battery_source])-requested}
            if self.recovery is not None:
                self.recovery.prepare(grant, observation, {k: str(v) for k, v in expected.items()})
            self.ledger.reserve(grant)  # durable before actuation; consumed even on failure
            with self.plant_lock:
                applied = self.plant.dispatch(command, signature(command, self.actuator_key),
                                              self.actuator_key, int(time.time()*1000))
            applied_at = time.monotonic()
            self.publish()
            self.pending = {'status': 'PENDING_BACNET_READBACK', 'intentId': command['intentId'],
                    'commandSHA256': applied['commandSHA256'], 'synthetic': True,
                    'afterSequence': observation['sequence'], 'appliedMonotonic': applied_at,
                    'expected': {k: str(v) for k, v in expected.items()}}
            return deepcopy(self.pending)

    def confirm(self, intent_id):
        with self.lock, self.bridge.lock:
            pending = self.pending
            if pending is None or intent_id != pending['intentId']:
                raise ValueError('In-memory dispatch context absent; reconcile durable intent')
            stored = self.ledger.inspect()
            grant = self.ledger.command()
            if stored['state'] != 'PENDING' or pending['intentId'] != grant['command']['intentId']:
                raise ValueError('No matching durable pending intent')
            # Recompute every expectation from trusted dispatch context retained
            # below by the MCP service; callers cannot supply a completion value.
            observation = self.bridge.fresh()
            if (observation['sequence'] <= pending['afterSequence']
                    or observation['readStartedMonotonic'] <= pending['appliedMonotonic']
                    or (not self.policy.readback_matches(grant['command'],observation['values'],pending['expected']) if self.policy is not None
                        else any(abs(number(observation['values'][k])-number(v)) > Decimal('.001') for k,v in pending['expected'].items()))):
                raise ValueError('Fresh post-actuation BACnet readback does not match')
            receipt = {'status': 'ACKNOWLEDGED_BY_BACNET_READBACK',
                       'intentId': pending['intentId'], 'commandSHA256': pending['commandSHA256'],
                       'observation': observation, 'synthetic': True, 'domainAdmission': False}
            if self.policy is not None:
                receipt['capabilityId']=self.policy.capability(grant['command'])['capabilityId']
                receipt['confirmationScope']='ASSET_POSTCONDITION_ONLY'
            if self.recovery is not None:
                self.recovery.record_readback(receipt)
            self.ledger.acknowledge(grant, receipt)
            if self.recovery is not None:
                self.recovery.acknowledged()
            return receipt
