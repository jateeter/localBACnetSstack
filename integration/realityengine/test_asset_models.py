"""Independent hand-derived energy/state oracles; no plant-as-oracle comparison."""
from copy import deepcopy
from decimal import Decimal as D
import json
from pathlib import Path
import tempfile
import unittest
import uuid
from btm_simulator import Plant,signature,KINDS
from provisioning import validate_manifest,device_rows,source_mapping
from durable_plant import DurablePlant

ROOT=Path(__file__).parent
KEY=b'isolated-all-assets-oracle-authority-0001'

def profile():return json.loads((ROOT/'all-assets-profile.json').read_text())
def only(*ids):
    p=profile();p['assets']=[a for a in p['assets'] if a['id'] in {'pcc',*ids}];return p

def command(plant,asset,op,value,ident='one'):
    c={'intentId':ident,'runId':plant.profile['runId'],'assetId':asset,'operation':op,'value':value,'issuedAtMs':0,'expiresAtMs':1000}
    return plant.dispatch(c,signature(c,KEY),KEY,0)
def n(plant,asset,prop):return D(plant.assets[asset]['state'][prop])

class AssetModels(unittest.TestCase):
    def close_decimal(self,actual,expected):self.assertLessEqual(abs(actual-expected),D('1e-24'))
    def test_all_sixteen_kinds_have_real_observations(self):
        p=Plant(profile());s=p.step(1000)
        self.assertEqual({x['assetKind'] for x in s['points']},KINDS)
        self.assertTrue(all(x['quality']=='GOOD_SYNTHETIC' for x in s['points']))
        self.assertFalse(s['domainAdmission'])
    def test_pv_inverter_conversion_and_disable_affect_pcc(self):
        p=Plant(only('pv','inverter'));p.step(60000)
        self.assertEqual(p.grid_kw,D('-3.8'));self.assertEqual(n(p,'inverter','loss_kw'),D('.2'))
        self.close_decimal(p.export_kwh,D('3.8')/60)
        command(p,'inverter','set_enabled','0');p.step(60000)
        self.assertEqual(p.grid_kw,0);self.assertEqual(n(p,'pv','active_power_kw'),0)
    def test_storage_efficiency_and_capacity_clipping_conserve_energy(self):
        p=Plant(only('battery'));command(p,'battery','dispatch_kw','4');p.step(60000)
        self.assertEqual(n(p,'battery','stored_kwh'),D(5)-D(5)/60)
        self.assertEqual(n(p,'battery','loss_kw'),1)
        p=Plant(only('battery'));command(p,'battery','dispatch_kw','-4');p.step(60000)
        self.assertEqual(n(p,'battery','stored_kwh'),D(5)+D('3.6')/60)
        self.assertEqual(n(p,'battery','loss_kw'),D('.4'))
        q=only('battery');q['assets'][1]['parameters']['stored_kwh']='0.01';p=Plant(q)
        command(p,'battery','dispatch_kw','4');p.step(60000)
        self.assertEqual(n(p,'battery','stored_kwh'),0);self.close_decimal(-p.grid_kw,D('.48'))
    def test_evse_updates_ev_without_double_counting(self):
        p=Plant(only('ev','evse'));p.step(60000)
        self.assertEqual(p.grid_kw,3);self.assertEqual(n(p,'ev','stored_kwh'),D(20)+D('2.7')/60)
        self.assertEqual(n(p,'evse','loss_kw'),D('.3'))
        command(p,'evse','set_charge_kw','0');p.step(60000);self.assertEqual(p.grid_kw,0)
    def test_ev_full_clips_and_missing_or_shared_link_refuses(self):
        q=only('ev','evse');q['assets'][1]['parameters']['stored_kwh']='39.99';p=Plant(q);p.step(60000)
        self.assertEqual(n(p,'ev','stored_kwh'),40);self.assertAlmostEqual(float(p.grid_kw),2/3)
        for change in ('absent','duplicate'):
            q=only('ev','evse')
            if change=='absent':q['assets'][-1]['evId']='missing'
            else:q['assets'].append({**deepcopy(q['assets'][-1]),'id':'second'})
            with self.assertRaises(ValueError):Plant(q)
    def test_hvac_lumped_temperature_heat_leak_and_upper_bound(self):
        p=Plant(only('hvac'));p.step(60000)
        # 6 kW heat - 0.5 kW envelope loss; 2 kWh/K capacity for 1/60 hour.
        self.assertEqual(n(p,'hvac','temperature_degC'),D(20)+D('5.5')/120)
        self.assertEqual(n(p,'hvac','thermal_loss_kw'),D('.5'))
        q=only('hvac');q['assets'][-1]['parameters']['initial_degC']='30';p=Plant(q);p.step(60000)
        self.assertEqual(n(p,'hvac','temperature_degC'),30);self.assertEqual(p.grid_kw,D('.5'))
    def test_thermal_storage_charge_discharge_and_standing_loss(self):
        p=Plant(only('thermal'));command(p,'thermal','dispatch_kw','-2');p.step(60000)
        self.assertEqual(p.grid_kw,1);self.assertEqual(n(p,'thermal','stored_kwh'),D(5)+D('1.95')/60)
        p=Plant(only('thermal'));command(p,'thermal','dispatch_kw','3');p.step(60000)
        self.assertEqual(p.grid_kw,0);self.assertEqual(n(p,'thermal','stored_kwh'),D(5)-D('3.05')/60)
    def test_transformer_import_export_and_meter_boundary(self):
        p=Plant(only('critical','transformer','meter'));p.step(60000)
        self.assertEqual(p.grid_kw,D('5.06'));self.assertEqual(n(p,'transformer','loss_kw'),D('.06'))
        q=only('pv','inverter','transformer');p=Plant(q);p.step(60000)
        self.assertEqual(p.grid_kw,D('-3.744224'))
        self.close_decimal(p.export_kwh,D('3.744224')/60)
    def test_overload_refuses_whole_step_without_partial_energy_mutation(self):
        q=only('critical','battery','transformer');q['assets'][-1]['parameters']['rated_kw']='1';p=Plant(q);before=deepcopy(p.__dict__)
        with self.assertRaises(ValueError):p.step(1000)
        self.assertEqual(p.__dict__,before)
    def test_trip_and_breaker_disconnection_prevent_reservoir_drain(self):
        for asset in ('breaker','protection'):
            p=Plant(only('critical','battery',asset));command(p,'battery','dispatch_kw','3')
            if asset=='breaker':command(p,'breaker','set_closed','0','two')
            else:p.assets['protection']['parameters']['trip_kw']='1'
            p.step(60000);self.assertEqual(p.grid_kw,0);self.assertEqual(n(p,'battery','stored_kwh'),5)
            self.assertEqual(n(p,'pcc','unserved_kw'),5)
            self.assertTrue(all(x['quality']=='UNQUALIFIED_ISLAND_BALANCE' for x in p.snapshot()['points']))
            if asset=='protection':
                with self.assertRaises(ValueError):command(p,'battery','dispatch_kw','0','three')
    def test_schedule_exact_boundary_integration_without_setpoint_escalation(self):
        p=Plant(only('flexible','controller','clock'));command(p,'flexible','set_load_kw','1');p.step(60000)
        # 1kW * half minute + 0.5kW * half minute = 0.0125kWh.
        self.assertEqual(p.import_kwh,D('.0125'));self.assertEqual(p.time_ms,60000);self.assertEqual(p.sequence,1)
        self.assertEqual(p.assets['flexible']['state']['set_load_kw'],'1')
        p.step(1000);self.assertEqual(p.grid_kw,1)
    def test_physical_invalid_inputs_and_bad_schedules_refuse(self):
        for asset,param,value in [('battery','charge_efficiency','0'),('inverter','efficiency','1.1'),('hvac','thermal_capacity_kwh_per_degC','0'),('transformer','no_load_loss_kw','-1'),('thermal','standing_loss_per_hour','2')]:
            q=profile();next(a for a in q['assets'] if a['id']==asset)['parameters'][param]=value
            with self.subTest(asset=asset),self.assertRaises(ValueError):Plant(q)
        q=profile();q['assets'][-2]['schedule'][1]['startMs']=20000
        with self.assertRaises(ValueError):Plant(q)
    def test_pv_curtailment_is_distinct_from_conversion_loss(self):
        p=Plant(only('pv','inverter'));command(p,'pv','set_limit_fraction','0.5');p.step(1000)
        self.assertEqual(p.grid_kw,D('-1.9'));self.assertEqual(n(p,'pv','curtailed_kw'),2)
        self.assertEqual(n(p,'inverter','loss_kw'),D('.1'))
        with self.assertRaises(ValueError):command(p,'pv','set_limit_fraction','1.1','too-large')
    def test_ev_session_and_target_capacity(self):
        p=Plant(only('ev','evse'));command(p,'ev','set_connected','0');p.step(60000)
        self.assertEqual(p.grid_kw,0);self.assertEqual(n(p,'ev','stored_kwh'),20)
        command(p,'ev','set_connected','1','connect');p.step(60000);self.assertEqual(p.grid_kw,3)
        q=only('ev','evse');q['assets'][1]['parameters']['target_soc_fraction']='0.5';p=Plant(q);p.step(60000);self.assertEqual(p.grid_kw,0)
    def test_storage_reserve_and_upper_soc_clip_with_no_creation(self):
        q=only('battery');q['assets'][1]['parameters'].update(reserve_fraction='0.5',max_soc_fraction='0.5');p=Plant(q)
        command(p,'battery','dispatch_kw','4');p.step(60000);self.assertEqual(p.grid_kw,0)
        command(p,'battery','dispatch_kw','-4','charge');p.step(60000);self.assertEqual(p.grid_kw,0)
    def test_cooling_and_passive_thermal_evolution_during_disconnect(self):
        q=only('hvac','thermal','breaker');q['assets'][1]['parameters']['thermal_direction']='-1';p=Plant(q);p.step(60000)
        self.assertEqual(n(p,'hvac','temperature_degC'),D(20)-D('6.5')/120)
        self.assertEqual(n(p,'hvac','ambient_exchange_kw'),-8)
        command(p,'breaker','set_closed','0');before=n(p,'hvac','temperature_degC');stored=n(p,'thermal','stored_kwh');p.step(60000)
        self.assertLess(n(p,'hvac','temperature_degC'),before);self.assertLess(n(p,'thermal','stored_kwh'),stored)
        self.assertEqual(p.grid_kw,0);self.assertEqual(n(p,'thermal','thermal_power_kw'),0)
    def test_thermal_timestep_failure_and_malformed_initial_state_are_atomic(self):
        q=only('hvac');q['assets'][1]['parameters']['ua_kw_per_degC']='1000';p=Plant(q);before=deepcopy(p.__dict__)
        with self.assertRaises(ValueError):p.step(60000)
        self.assertEqual(p.__dict__,before)
        q=only('critical');q['assets'][1]['initial']={'set_closed':'1'}
        with self.assertRaises(ValueError):Plant(q)
    def test_coupled_electric_balance_and_heating_conversion_oracles(self):
        p=Plant(profile());p.step(1000)
        self.assertEqual(p.grid_kw,D('8.276896'))
        self.assertEqual(n(p,'hvac','thermal_power_kw'),n(p,'hvac','active_power_kw')+n(p,'hvac','ambient_exchange_kw'))
        self.assertEqual(n(p,'inverter','active_power_kw'),D('-3.8'))

    def test_bad_types_fraction_and_deadlines_are_refused(self):
        for value in (None,[],{},dict(profile(),unknown=True)):
            with self.subTest(value=value),self.assertRaises(ValueError):Plant(value)
        for value in ('NaN','Infinity','garbage',True):
            q=profile();q['assets'][-2]['schedule'][0]['fraction']=value
            with self.subTest(value=value),self.assertRaises(ValueError):Plant(q)
        q=only('battery');q['assets'][1]['initial']={'dispatch_kw':'garbage'}
        with self.assertRaises(ValueError):Plant(q)
        p=Plant(only('battery'));c={'intentId':'bad','runId':p.profile['runId'],'assetId':'battery','operation':'dispatch_kw','value':'1','issuedAtMs':False,'expiresAtMs':1000}
        with self.assertRaises(ValueError):p.dispatch(c,signature(c,KEY),KEY,0)

    def test_open_bus_does_not_invent_transformer_overload_or_losses(self):
        q=only('critical','transformer','breaker');q['assets'][2]['parameters']['rated_kw']='1';p=Plant(q)
        command(p,'breaker','set_closed','0');p.step(1000)
        self.assertEqual(p.grid_kw,0);self.assertEqual(n(p,'transformer','loss_kw'),0)
        self.assertEqual(n(p,'pcc','unserved_kw'),5)

    def test_battery_inverter_losses_are_not_battery_path_rollup(self):
        q=only('battery','inverter');next(a for a in q['assets'] if a['id']=='battery')['inverterId']='inverter';p=Plant(q)
        command(p,'battery','dispatch_kw','3.8');p.step(60000)
        # 5kW chemical energy -> 4kW DC -> 3.8kW bus.
        self.close_decimal(n(p,'battery','stored_kwh'),D(5)-D(5)/60)
        self.close_decimal(n(p,'inverter','loss_kw'),D('.2'))
        self.close_decimal(n(p,'battery','loss_kw'),D('1.2'))
        p=Plant(q);command(p,'battery','dispatch_kw','-4');p.step(60000)
        # 4kW bus -> 3.8kW DC -> 3.42kW chemical charge.
        self.close_decimal(n(p,'inverter','loss_kw'),D('.2'))
        self.close_decimal(n(p,'battery','loss_kw'),D('.58'))
        self.close_decimal(n(p,'battery','stored_kwh'),D(5)+D('3.42')/60)

    def test_all_assets_manifest_is_semantically_backed_and_normalized(self):
        m=json.loads((ROOT/'all-assets-manifest.json').read_text());validate_manifest(m);snap=Plant(m['plant']).step(1000)
        points={(x['assetId'],x['property']):D(x['value']) for x in snap['points']}
        kinds=set()
        for device in m['devices']:
            rows=device_rows(m,device,snap);self.assertEqual(len(rows.splitlines()),len(device['points']))
            source_mapping(m,device)
            for p in device['points']:
                self.assertTrue(0<=points[p['assetId'],p['property']]*D(p['scale'])+D(p['bias'])<=1)
                kinds.add(next(a['kind'] for a in m['plant']['assets'] if a['id']==p['assetId']))
        self.assertEqual(kinds,KINDS)
    def test_durable_all_assets_restore_and_source_change_refuses(self):
        m=json.loads((ROOT/'all-assets-manifest.json').read_text())
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/'model';owner=str(uuid.uuid4());s=DurablePlant(path,m,owner,create=True,clock_ms=lambda:100)
            s.step(1000);expected=s.observe();reopened=DurablePlant(path,m,owner,clock_ms=lambda:100)
            self.assertEqual(reopened.observe(),expected)
            changed=deepcopy(m);changed['plant']['assets'][2]['parameters']['rated_kw']='4'
            with self.assertRaises(ValueError):DurablePlant(path,changed,owner,clock_ms=lambda:100)

if __name__=='__main__':unittest.main()
