"""Bounded, deterministic energy asset models for the BACnet working surrogate.

Positive electrical power imports from the facility bus; positive storage
commands discharge. These are nominal lumped energy models, not EMT, grid-forming,
protection coordination, battery chemistry or physical equipment qualification.
"""
from decimal import Decimal as D, InvalidOperation
import re

POWER_KINDS={'pv','storage','critical_load','flexible_load','evse','hvac','thermal_storage'}
FIELDS={
 'pcc':set(),'meter':set(),'breaker':set(),'clock':set(),
 'critical_load':{'rated_kw'},'flexible_load':{'rated_kw'},
 'pv':{'rated_kw'},
 'storage':{'rated_kw','capacity_kwh','stored_kwh','charge_efficiency','discharge_efficiency','reserve_fraction','max_soc_fraction'},
 'ev':{'capacity_kwh','stored_kwh','target_soc_fraction'},
 'evse':{'rated_kw','charge_efficiency'},
 'inverter':{'rated_kw','efficiency'},
 'hvac':{'rated_kw','cop','thermal_capacity_kwh_per_degC','ambient_degC','initial_degC','min_degC','max_degC','ua_kw_per_degC','thermal_direction'},
 'thermal_storage':{'rated_kw','capacity_kwh','stored_kwh','charge_cop','standing_loss_per_hour'},
 'transformer':{'rated_kw','no_load_loss_kw','resistance_loss_fraction'},
 'protection':{'trip_kw'},'controller':{'period_ms'},
}

def val(row,name,default='0'):return D(row.get('parameters',{}).get(name,default))
def put(row,**values):row['state'].update({k:str(v) for k,v in values.items()})
def setting(row,name,default='0'):return D(row['state'].get(name,default))

def validate(assets):
    linked_inverters=set();linked_evs=set();controlled=set()
    for row in assets.values():
        kind=row['kind'];p=row.get('parameters',{});s=row['state']
        if any(not isinstance(row[name],str) for name in ('inverterId','evId','controlledAssetId') if name in row):raise ValueError('Typed asset relationship required')
        if set(row)-{'id','kind','parameters','initial','state','quality','inverterId','evId','controlledAssetId','schedule'}:raise ValueError('Unknown asset field')
        if not isinstance(row['id'],str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}',row['id']):raise ValueError('Stable bounded asset identity required')
        if set(p)-FIELDS[kind]:raise ValueError('Unknown model parameter')
        for name in ('rated_kw','ua_kw_per_degC','no_load_loss_kw','resistance_loss_fraction','standing_loss_per_hour','trip_kw'):
            if name in p and val(row,name)<0:raise ValueError('Nonnegative physical parameter required')
        for name in ('charge_efficiency','discharge_efficiency','efficiency'):
            if name in p and not 0<val(row,name)<=1:raise ValueError('Efficiency must be in (0,1]')
        if kind in POWER_KINDS|{'inverter','transformer'} and ('rated_kw' not in p or val(row,'rated_kw')<=0):raise ValueError('Positive rated power required')
        if kind=='evse':
            target=assets.get(row.get('evId'))
            if not target or target['kind']!='ev' or target['id'] in linked_evs:raise ValueError('Unique explicit EV/EVSE relationship required')
            linked_evs.add(target['id'])
        if 'inverterId' in row:
            target=assets.get(row['inverterId'])
            if kind not in {'pv','storage'} or not target or target['kind']!='inverter' or target['id'] in linked_inverters:raise ValueError('Unique explicit DER/inverter relationship required')
            linked_inverters.add(target['id'])
        if kind=='hvac':
            required=FIELDS[kind]-{'rated_kw','thermal_direction'}
            if not required<=p.keys() or val(row,'cop')<=0 or val(row,'thermal_capacity_kwh_per_degC')<=0:raise ValueError('Explicit HVAC thermal model required')
            if not val(row,'min_degC')<=val(row,'initial_degC')<=val(row,'max_degC') or not val(row,'min_degC')<=val(row,'ambient_degC')<=val(row,'max_degC'):raise ValueError('HVAC initial/ambient bounds differ')
            put(row,temperature_degC=val(row,'initial_degC'))
        if kind=='storage' and not 0<=val(row,'reserve_fraction')<=val(row,'stored_kwh')/val(row,'capacity_kwh')<=val(row,'max_soc_fraction','1')<=1:raise ValueError('Invalid storage reserve/SOC bounds')
        if kind=='ev' and not val(row,'stored_kwh')/val(row,'capacity_kwh')<=val(row,'target_soc_fraction','1')<=1:raise ValueError('Invalid EV target SOC')
        if kind=='hvac' and val(row,'thermal_direction','1') not in (-1,1):raise ValueError('Explicit heating/cooling direction required')
        if kind=='thermal_storage' and (val(row,'charge_cop','1')<=0 or val(row,'standing_loss_per_hour')>1):raise ValueError('Invalid thermal conversion/loss')
        if kind in {'storage','ev','thermal_storage'}:put(row,stored_kwh=val(row,'stored_kwh'),soc_fraction=val(row,'stored_kwh')/val(row,'capacity_kwh'))
        if kind=='controller':
            target=assets.get(row.get('controlledAssetId'));period=val(row,'period_ms')
            if not target or target['kind'] not in {'flexible_load','evse','hvac'} or target['id'] in controlled or period!=int(period) or not 1000<=period<=86400000:raise ValueError('Explicit unique scheduled target and bounded period required')
            controlled.add(target['id']);end=0;entries=row.get('schedule')
            if not isinstance(entries,list) or not 1<=len(entries)<=32:raise ValueError('Bounded schedule required')
            for entry in entries:
                if not isinstance(entry,dict) or set(entry)!={'startMs','endMs','fraction'} or type(entry['startMs']) is not int or type(entry['endMs']) is not int or not end<=entry['startMs']<entry['endMs']<=period:raise ValueError('Ordered nonoverlapping schedule required')
                fraction=entry['fraction']
                try:parsed=D(fraction) if isinstance(fraction,str) else None
                except InvalidOperation:raise ValueError('Exact schedule decimal required')
                if not isinstance(fraction,str) or len(fraction)>64 or not D(fraction).is_finite() or not 0<=D(fraction)<=1:raise ValueError('Bounded exact schedule fraction required')
                end=entry['endMs']
        initial_allowed={'storage':{'dispatch_kw'},'thermal_storage':{'dispatch_kw'},'flexible_load':{'set_load_kw'},'hvac':{'set_load_kw'},'evse':{'set_charge_kw'},'breaker':{'set_closed'},'inverter':{'set_enabled'},'protection':{'tripped'},'pv':{'set_limit_fraction'},'ev':{'set_connected'}}
        if set(row.get('initial',{}))-initial_allowed.get(kind,set()):raise ValueError('Initial state not applicable to asset')
        for link,owner_kind in [('evId',{'evse'}),('inverterId',{'pv','storage'}),('controlledAssetId',{'controller'}),('schedule',{'controller'})]:
            if link in row and kind not in owner_kind:raise ValueError('Relationship not applicable to asset')
        allowed={'set_closed','set_enabled','dispatch_kw','set_load_kw','set_charge_kw','set_connected','set_limit_fraction','tripped','temperature_degC','stored_kwh','soc_fraction'}
        if set(s)-allowed:raise ValueError('Unsupported initial state')
        if 'tripped' in s and (kind!='protection' or type(s['tripped']) is not bool):raise ValueError('Explicit boolean protection state required')
        for name,value in s.items():
            if name=='tripped':continue
            try:parsed=D(value) if isinstance(value,str) else None
            except InvalidOperation:raise ValueError('Exact initial state decimal required')
            if not isinstance(value,str) or len(value)>64 or not D(value).is_finite():raise ValueError('Exact finite initial state required')
            v=D(value)
            if name in {'set_closed','set_enabled','set_connected'} and v not in (0,1):raise ValueError('Binary initial state required')
            if name=='set_limit_fraction' and not 0<=v<=1:raise ValueError('Initial fraction outside bounds')
            if name in {'set_load_kw','set_charge_kw','dispatch_kw'} and (abs(v)>val(row,'rated_kw') or (name!='dispatch_kw' and v<0)):raise ValueError('Initial setpoint outside envelope')
    if sum(a['kind']=='transformer' for a in assets.values())>1:raise ValueError('One explicit series transformer supported')


def segments(assets,start,end):
    edges={start,end}
    for a in assets.values():
        if a['kind']!='controller':continue
        period=int(val(a,'period_ms'))
        for cycle in range(start//period,end//period+1):
            for entry in a['schedule']:
                for name in ('startMs','endMs'):
                    edge=cycle*period+entry[name]
                    if start<edge<end:edges.add(edge)
    if len(edges)>258:raise ValueError('Schedule step subdivision budget exceeded')
    ordered=sorted(edges);return zip(ordered,ordered[1:])


def advance(plant,dt_ms,sun):
    # Compute prospective flows before changing any reservoir or meter.
    assets=plant.assets;dt=D(dt_ms)/D(3600000);flows={};updates={};losses={};inverter_losses={};unserved=D(0)
    fractions={}
    for a in assets.values():
        if a['kind']!='controller':continue
        phase=plant.time_ms%int(val(a,'period_ms'));fraction=D(0)
        for e in a['schedule']:
            if e['startMs']<=phase<e['endMs']:fraction=D(e['fraction']);break
        fractions[a['controlledAssetId']]=fraction;put(a,schedule_fraction=fraction)
    for a in assets.values():
        kind=a['kind'];s=a['state'];ident=a['id'];kw=D(0);fraction=fractions.get(ident,D(1))
        inv=assets.get(a.get('inverterId'));enabled=inv is None or setting(inv,'set_enabled','1')==1
        limit=val(a,'rated_kw');inv_eff=val(inv,'efficiency','1') if inv else D(1)
        if inv:limit=min(limit,val(inv,'rated_kw'))
        if kind in {'critical_load','flexible_load','hvac','evse'}:
            kw=setting(a,'set_load_kw',s.get('set_charge_kw',str(val(a,'rated_kw'))))*fraction
        if kind=='pv':
            dc=val(a,'rated_kw')*sun;kw=-min(dc*setting(a,'set_limit_fraction','1')*inv_eff,limit) if enabled else D(0)
            used=-kw/inv_eff;losses[ident]=used+kw
            inverter_losses[ident]=losses[ident]
            updates[ident]={'available_power_kw':dc,'curtailed_kw':dc-used}
        elif kind=='storage':
            request=setting(a,'dispatch_kw') if enabled else D(0);stored=val(a,'stored_kwh');cap=val(a,'capacity_kwh')
            discharge=val(a,'discharge_efficiency','1')*inv_eff;charge=val(a,'charge_efficiency','1')*inv_eff
            if request>=0:
                output=min(request,limit,(stored-cap*val(a,'reserve_fraction'))*discharge/dt);delta=-output*dt/discharge;kw=-output;losses[ident]=output/discharge-output
                inverter_losses[ident]=output/inv_eff-output
            else:
                absorbed=min(-request,limit,(cap*val(a,'max_soc_fraction','1')-stored)/charge/dt);delta=absorbed*charge*dt;kw=absorbed;losses[ident]=absorbed*(1-charge)
                inverter_losses[ident]=absorbed*(1-inv_eff)
            updates[ident]={'stored_kwh':stored+delta}
        elif kind=='evse':
            ev=assets[a['evId']];eff=val(a,'charge_efficiency','1');stored=val(ev,'stored_kwh')
            kw=min(kw,(val(ev,'capacity_kwh')*val(ev,'target_soc_fraction','1')-stored)/eff/dt) if setting(ev,'set_connected','1')==1 else D(0)
            updates[ev['id']]={'stored_kwh':stored+kw*eff*dt,'active_power_kw':kw*eff}
            losses[ident]=kw*(1-eff)
        elif kind=='hvac':
            temp=setting(a,'temperature_degC');leak=val(a,'ua_kw_per_degC')*(temp-val(a,'ambient_degC'));cap=val(a,'thermal_capacity_kwh_per_degC');cop=val(a,'cop')
            if dt*val(a,'ua_kw_per_degC')/cap>1:raise ValueError('HVAC timestep outside explicit thermal stability bound')
            direction=val(a,'thermal_direction','1')
            allowed=((val(a,'max_degC')-temp)*cap/dt+leak)/cop if direction==1 else ((temp-val(a,'min_degC'))*cap/dt-leak)/cop
            kw=min(kw,max(D(0),allowed))
            updates[ident]={'temperature_degC':temp+(direction*kw*cop-leak)*dt/cap,'thermal_power_kw':direction*kw*cop,'ambient_exchange_kw':direction*kw*cop-kw,'thermal_loss_kw':leak}
        elif kind=='thermal_storage':
            stored=val(a,'stored_kwh');cap=val(a,'capacity_kwh');loss=min(stored/dt,stored*val(a,'standing_loss_per_hour'));available=stored-loss*dt
            request=setting(a,'dispatch_kw');cop=val(a,'charge_cop','1')
            if request>=0:thermal=min(request,limit,available/dt);delta=-thermal*dt;kw=D(0)
            else:thermal=-min(-request,limit,(cap-available)/dt);delta=-thermal*dt;kw=-thermal/cop
            updates[ident]={'stored_kwh':available+delta,'thermal_power_kw':thermal,'ambient_exchange_kw':-thermal-kw if thermal<0 else D(0),'thermal_loss_kw':loss}
        if kind in POWER_KINDS:flows[ident]=kw
    bus_enabled=not any(a['kind']=='protection' and a['state'].get('tripped',False) for a in assets.values()) and all(setting(a,'set_closed','1')==1 for a in assets.values() if a['kind']=='breaker')
    power=sum(flows.values(),D(0));transformer=next((a for a in assets.values() if a['kind']=='transformer'),None)
    transformer_loss=D(0)
    if transformer:
        rated=val(transformer,'rated_kw')
        if bus_enabled and abs(power)>rated:raise ValueError('Transformer loading envelope exceeded; no implicit overload model')
        transformer_loss=(val(transformer,'no_load_loss_kw')+power*power/rated*val(transformer,'resistance_loss_fraction')) if bus_enabled else D(0)
    for a in assets.values():
        if bus_enabled and a['kind']=='protection' and 'trip_kw' in a.get('parameters',{}) and abs(power+transformer_loss)>val(a,'trip_kw'):a['state']['tripped']=True
    trip=any(a['kind']=='protection' and a['state'].get('tripped',False) for a in assets.values())
    connected=not trip and all(setting(a,'set_closed','1')==1 for a in assets.values() if a['kind']=='breaker')
    if not connected:unserved=sum((max(D(0),flows.get(a['id'],D(0))) for a in assets.values() if a['kind'] in {'critical_load','flexible_load','hvac','evse'}),D(0))
    # No island supply, energy drain or invented grid-forming behaviour.
    for a in assets.values():
        ident=a['id'];kind=a['kind'];data=updates.get(ident,{})
        if not connected:
            if kind=='hvac':
                data={'temperature_degC':setting(a,'temperature_degC')-data['thermal_loss_kw']*dt/val(a,'thermal_capacity_kwh_per_degC'),'thermal_power_kw':D(0),'ambient_exchange_kw':D(0),'thermal_loss_kw':data['thermal_loss_kw']}
            elif kind=='thermal_storage':data={'stored_kwh':val(a,'stored_kwh')-data['thermal_loss_kw']*dt,'thermal_power_kw':D(0),'ambient_exchange_kw':D(0),'thermal_loss_kw':data['thermal_loss_kw']}
            else:data={}
        if data:
            for name,value in data.items():
                if name=='stored_kwh':
                    value=min(val(a,'capacity_kwh'),max(D(0),value));a['parameters'][name]=str(value)
                put(a,**{name:value})

        if kind in POWER_KINDS:put(a,active_power_kw=flows[ident] if connected else D(0),loss_kw=losses.get(ident,D(0)) if connected else D(0))
        if kind in {'storage','ev','thermal_storage'}:
            put(a,stored_kwh=val(a,'stored_kwh'),soc_fraction=val(a,'stored_kwh')/val(a,'capacity_kwh'))
        if kind=='ev' and (not connected or ident not in updates):put(a,active_power_kw=D(0))
        if kind=='inverter':
            linked=next((x for x in assets.values() if x.get('inverterId')==ident),None)
            put(a,active_power_kw=flows.get(linked['id'],D(0)) if linked and connected else D(0),loss_kw=inverter_losses.get(linked['id'],D(0)) if linked and connected else D(0))
        if kind=='transformer':put(a,net_import_kw=power+transformer_loss if connected else D(0),loss_kw=transformer_loss if connected else D(0))
        if kind=='pcc':put(a,unserved_kw=unserved)
        a['quality']='GOOD_SYNTHETIC' if connected else 'UNQUALIFIED_ISLAND_BALANCE'
    plant.grid_kw=power+transformer_loss if connected else D(0)
    plant.import_kwh+=max(plant.grid_kw,D(0))*dt;plant.export_kwh+=max(-plant.grid_kw,D(0))*dt
    plant.time_ms+=dt_ms
