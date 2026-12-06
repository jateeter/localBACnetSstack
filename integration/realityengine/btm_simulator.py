#!/usr/bin/env python3
"""Deterministic reduced-order behind-meter plant; BACnet is its observation surface."""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json

D=Decimal
KINDS={'pcc','meter','pv','storage','inverter','critical_load','flexible_load','ev','evse','hvac','thermal_storage','transformer','breaker','protection','controller','clock'}
ACTUATIONS={'storage':{'dispatch_kw'},'flexible_load':{'set_load_kw'},'evse':{'set_charge_kw'},'hvac':{'set_load_kw'},'breaker':{'set_closed'},'inverter':{'set_enabled'}}

def number(value):
    if not isinstance(value,str) or len(value)>64:raise ValueError('Exact decimal string required')
    try:result=D(value)
    except InvalidOperation:raise ValueError('Invalid decimal')
    if not result.is_finite():raise ValueError('Finite decimal required')
    return result


def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':')).encode()


def signature(command,key):return hmac.new(key,canonical(command),hashlib.sha256).hexdigest()


class Plant:
    def __init__(self,profile):
        if profile.get('syntheticOnly') is not True:raise ValueError('Synthetic-only profile required')
        if not 1<=len(profile['assets'])<=256:raise ValueError('Bounded asset inventory required')
        self.profile=deepcopy(profile);self.assets={};self.sequence=0;self.time_ms=0;self.receipts={}
        for row in profile['assets']:
            if row['kind'] not in KINDS or row['id'] in self.assets:raise ValueError('Unknown/duplicate asset')
            for name,value in row.get('parameters',{}).items():number(value)
            if row['kind'] in {'storage','ev','thermal_storage'}:
                cap=number(row['parameters']['capacity_kwh']);stored=number(row['parameters']['stored_kwh'])
                if cap<=0 or not 0<=stored<=cap:raise ValueError('Invalid storage bounds')
            self.assets[row['id']]={**deepcopy(row),'state':deepcopy(row.get('initial',{})),'quality':'GOOD_SYNTHETIC'}
        if sum(a['kind']=='pcc' for a in self.assets.values())!=1:raise ValueError('One explicit PCC required')
        self.import_kwh=D(0);self.export_kwh=D(0);self.grid_kw=D(0)

    def dispatch(self,command,mac,key,now_ms):
        # The authority signs exact run/asset/operation/value/deadline content.
        # A model-supplied authorized=true flag is never consulted.
        if not isinstance(key,bytes) or len(key)<32:raise ValueError('Pinned authority key of at least32 bytes required')
        required={'intentId','runId','assetId','operation','value','issuedAtMs','expiresAtMs'}
        if set(command)!=required or not hmac.compare_digest(signature(command,key),mac):raise ValueError('Untrusted dispatch')
        if command['runId']!=self.profile['runId'] or not command['issuedAtMs']<=now_ms<command['expiresAtMs'] or command['expiresAtMs']-command['issuedAtMs']>1000:raise ValueError('Dispatch scope/deadline rejected')
        asset=self.assets.get(command['assetId'])
        if not asset or command['operation'] not in ACTUATIONS.get(asset['kind'],set()):raise ValueError('Operation not granted for asset')
        digest=hashlib.sha256(canonical(command)).hexdigest();ident=command['intentId']
        if ident in self.receipts:
            if self.receipts[ident]['commandSHA256']!=digest:raise ValueError('Conflicting replay')
            return {**self.receipts[ident],'replayed':True}
        value=number(command['value']);p=asset.get('parameters',{})
        if command['operation'] in {'set_closed','set_enabled'}:
            if value not in {D(0),D(1)}:raise ValueError('Binary state required')
        else:
            limit=number(p['rated_kw'])
            if abs(value)>limit or (asset['kind']!='storage' and value<0):raise ValueError('Asset envelope exceeded')
        if any(a['kind']=='protection' and a['state'].get('tripped',False) for a in self.assets.values()):raise ValueError('Protection latched')
        asset['state'][command['operation']]=str(value)
        receipt={'intentId':ident,'commandSHA256':digest,'status':'APPLIED_SETPOINT_AWAITING_BACNET_READBACK','synthetic':True,'replayed':False}
        self.receipts[ident]=receipt;return deepcopy(receipt)

    def step(self,dt_ms,irradiance='1'):
        if type(dt_ms) is not int or not 1<=dt_ms<=60000:raise ValueError('Bounded explicit logical step required')
        sun=number(irradiance)
        if not 0<=sun<=1:raise ValueError('Irradiance fraction outside bounds')
        dt=D(dt_ms)/D(3600000);power=D(0);trip=any(a['kind']=='protection' and a['state'].get('tripped',False) for a in self.assets.values())
        for a in self.assets.values():
            p=a.get('parameters',{});s=a['state'];kind=a['kind'];kw=D(0)
            if kind in {'critical_load','flexible_load','hvac','evse'}:
                kw=number(s.get('set_load_kw',s.get('set_charge_kw',p.get('rated_kw','0'))))
            elif kind=='pv':kw=-number(p['rated_kw'])*sun
            elif kind=='storage' and not trip:
                requested=number(s.get('dispatch_kw','0'));stored=number(p['stored_kwh']);cap=number(p['capacity_kwh'])
                requested=max(-(cap-stored)/dt,min(stored/dt,requested));p['stored_kwh']=str(stored-requested*dt);kw=-requested
                s['stored_kwh']=p['stored_kwh'];s['soc_fraction']=str(number(p['stored_kwh'])/cap)
            if trip:kw=D(0)
            if kind in {'critical_load','flexible_load','hvac','evse','pv','storage'}:
                s['active_power_kw']=str(kw);power+=kw
        breakers=[a for a in self.assets.values() if a['kind']=='breaker']
        connected=not trip and all(a['state'].get('set_closed','1')=='1' for a in breakers)
        self.grid_kw=power if connected else D(0)
        if not connected and power!=0:
            # No invented grid-forming/stability proof in this reduced model.
            for a in self.assets.values():a['quality']='UNQUALIFIED_ISLAND_BALANCE'
        else:
            for a in self.assets.values():a['quality']='GOOD_SYNTHETIC'
        self.import_kwh+=max(self.grid_kw,D(0))*dt;self.export_kwh+=max(-self.grid_kw,D(0))*dt
        self.time_ms+=dt_ms;self.sequence+=1;return self.snapshot()

    def snapshot(self):
        points=[]
        def add(asset,prop,value,unit):
            points.append({'sourceId':self.profile['runId']+'.'+asset['id']+'.'+prop,'assetId':asset['id'],'assetKind':asset['kind'],'property':prop,'value':value,'unit':unit,'quality':asset['quality'],'synthetic':True,'sequence':self.sequence,'logicalTimeMs':self.time_ms})
        for a in self.assets.values():
            if 'active_power_kw' in a['state']:add(a,'active_power_kw',a['state']['active_power_kw'],'kW')
            if a['kind'] in {'meter','transformer'}:add(a,'net_import_kw',str(self.grid_kw),'kW')
            if a['kind']=='breaker':add(a,'closed',a['state'].get('set_closed','1'),'1')
            if a['kind']=='inverter':add(a,'enabled',a['state'].get('set_enabled','1'),'1')
            if a['kind']=='protection':add(a,'tripped','1' if a['state'].get('tripped',False) else '0','1')
            if a['kind']=='clock':add(a,'logical_time_ms',str(self.time_ms),'ms')
            if a['kind']=='controller':add(a,'dispatch_sequence',str(self.sequence),'1')
            for prop,unit in [('stored_kwh','kWh'),('soc_fraction','1')]:
                if prop in a['state']:add(a,prop,a['state'][prop],unit)
            if a['kind']=='pcc':
                add(a,'net_import_kw',str(self.grid_kw),'kW');add(a,'import_kwh',str(self.import_kwh),'kWh');add(a,'export_kwh',str(self.export_kwh),'kWh')
        return {'runId':self.profile['runId'],'sequence':self.sequence,'logicalTimeMs':self.time_ms,'points':points,'fidelity':'REDUCED_ORDER_COMPONENT_NOT_COMPLETE_PHYSICAL_OR_FSGIM_QUALIFICATION','nativeBACnetReadback':False,'domainAdmission':False}
