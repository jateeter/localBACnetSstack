#!/usr/bin/env python3
"""Reproduce the explicit all-assets template and model contract, never runtime state."""
import argparse
import hashlib
import json
from pathlib import Path
from btm_simulator import Plant,ACTUATIONS
from provisioning import validate_manifest

ROOT=Path(__file__).parent
EQUATIONS={
 'pcc':'P_grid=sum(asset AC powers)+transformer loss; directional kWh=integral(max(+/-P_grid,0))',
 'meter':'Facility PCC directional counters; does not double count as electrical demand',
 'pv':'P_AC=-min(irradiance*rated*curtailment-limit*inverter-efficiency,inverter-rating); curtailment separate from conversion loss',
 'inverter':'One explicit PV/storage link; enabled/rating/efficiency gate actual DER flow; no independent duplicate PCC demand',
 'storage':'Positive dispatch discharges; delta-E=-P_discharge*dt/eta or +P_charge*eta*dt; capacity/reserve/upper-SOC clip',
 'ev':'Unique explicit EVSE supplies delta-E=P_EVSE*eta*dt up to target SOC; disconnected EV takes zero charge',
 'evse':'AC charge demand clipped by charger rating, EV connection and remaining target capacity; losses=P_AC*(1-eta)',
 'hvac':'Heating/cooling: delta-T=(direction*COP*P_AC-UA*(T-T_ambient))*dt/C; thermal bounds and dt*UA/C<=1',
 'thermal_storage':'Thermal standing loss=E*loss-rate; signed thermal dispatch clips energy/capacity; charging P_AC=P_thermal/COP; passive loss continues while disconnected',
 'transformer':'One series transformer; loss=P_facility^2/rated*resistance-loss-fraction+no-load-loss; same loss adds to import or reduces export',
 'critical_load':'Fixed nonnegative rated AC demand; no remotely granted shedding operation',
 'flexible_load':'Signed load setpoint within rating; approved profile schedule may only derate it',
 'breaker':'Signed binary contact gates the entire modeled bus; no reclosure synchronization or contact independence claim',
 'protection':'Optional absolute PCC kW threshold latches trip; all subsequent commands refused; no automatic reset or relay coordination claim',
 'controller':'Immutable owner-profile periodic half-open intervals derate one target; steps split exactly at schedule boundaries; gaps=zero',
 'clock':'Explicit bounded logical timestep and monotonic step sequence; seconds observation is distinct from UTC/network latency',
}

def artifacts():
    profile=json.loads((ROOT/'all-assets-profile.json').read_text());snapshot=Plant(profile).step(1000)
    points=[p for p in snapshot['points'] if p['unit']!='ms']
    manifest={'schemaVersion':'1.0.0','kind':'SYNTHETIC_BACNET_PROVIDER_MANIFEST','runId':profile['runId'],'syntheticOnly':True,'domainAdmission':False,'vectorDimension':128,'ttlMs':5000,'maxReadMs':25000,'stepMs':1000,'hub':{'deviceInstance':3910000,'peerName':'all-assets-hub'},'devices':[],'plant':profile}
    device_count=(len(points)+23)//24;size=(len(points)+device_count-1)//device_count
    for group in range(device_count):
        device={'id':'assets-'+str(group),'deviceInstance':3910001+group,'peerName':'assets-'+str(group),'points':[]}
        for i,p in enumerate(points[group*size:(group+1)*size],group*size):
            scale,bias=('.001','.5') if p['unit']=='kW' else (('.001','0') if p['unit']=='kWh' else (('.01','.5') if p['unit']=='degC' else (('.00000001','0') if p['unit']=='s' or p['property']=='dispatch_sequence' else ('1','0'))))
            device['points'].append({'instance':i+1,'assetId':p['assetId'],'property':p['property'],'unit':p['unit'],'sourceId':p['sourceId'],'offset':i,'scale':scale,'bias':bias})
        manifest['devices'].append(device)
    validate_manifest(manifest)
    contract={'kind':'NOMINAL_REDUCED_ORDER_ALL_ASSET_MODEL_CONTRACT','workingAuthority':'BACNET_AS_FSGIM_SURROGATE','formalFsgimTextRequired':False,'formalEquivalenceClaimed':False,'nominalModelKinds':len(profile['assets']),'nativeObjectSurface':'READ_ONLY_ANALOG_INPUT_WITH_EXPLICIT_SEMANTICS_NOT_NATIVE_SCHEDULE_OR_OUTPUT_OBJECT_QUALIFICATION','modelSourceSHA256':{name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ['btm_simulator.py','asset_models.py']},'templates':[], 'numericalOracleTolerance':'1e-24 Decimal for hand-derived arithmetic; native BACnet REAL tests use explicit absolute/relative tolerance, not physical accuracy','sampleConvention':'End timestamp with final-subinterval power; energy integrates every schedule subinterval; no UTC/event-time equivalence', 'boundary':'One connected balanced nominal AC energy bus; no voltage/frequency/reactive-power/dynamic grid-forming model','domainAdmission':False}
    for a in profile['assets']:
        contract['templates'].append({'kind':a['kind'],'assetId':a['id'],'signedOperations':sorted(ACTUATIONS.get(a['kind'],set())),'parameters':a.get('parameters',{}),'relationships':{k:a[k] for k in ['inverterId','evId','controlledAssetId'] if k in a},'observations':[{k:p[k] for k in ['property','unit']} for p in points if p['assetId']==a['id']],'modelEquation':EQUATIONS[a['kind']],'oracleTests':'test_asset_models.py','fullStandardsClassQualified':False})
    policy=json.loads((ROOT/'fsgim-surrogate-policy.json').read_text())
    policy['modelContract']={'path':'integration/realityengine/asset-model-contract.json','sha256':hashlib.sha256((json.dumps(contract,indent=2)+'\n').encode()).hexdigest()}
    from capability_policy import CapabilityPolicy
    capabilities=CapabilityPolicy(manifest).describe();representation=capabilities.pop('nativeRepresentation')
    capabilities['nativeRepresentation']={k:v for k,v in representation.items() if k!='content'}
    capabilities['nativeRepresentation']['path']='per-asset-services.owl'
    capabilities['optInRequired']=True
    return {'all-assets-manifest.json':manifest,'asset-model-contract.json':contract,'fsgim-surrogate-policy.json':policy,
            'per-asset-capabilities.json':capabilities,'per-asset-services.owl':representation['content']}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--write',action='store_true');args=p.parse_args()
    for name,value in artifacts().items():
        raw=value if isinstance(value,str) else json.dumps(value,indent=2)+'\n';path=ROOT/name
        if args.write:path.write_text(raw)
        elif not path.is_file() or path.read_text()!=raw:raise ValueError('Template drift: '+name)
    print(json.dumps({'result':'PASS','artifacts':5,'runtimeStateWritten':False}))

if __name__=='__main__':main()
