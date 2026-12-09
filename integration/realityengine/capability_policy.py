"""Trusted manifest-derived per-asset postconditions, not caller supplied targets.

The native signer grants one exact command. Discovery conveys no permission.
Readback confirms the declared asset postcondition, not a whole-facility oracle.
"""
from copy import deepcopy
import hashlib
from xml.sax.saxutils import escape
from btm_simulator import canonical,number

PROFILE='PER_ASSET_NOMINAL_V1'
OPERATIONS={'storage':{'dispatch_kw':'active_power_kw'},'flexible_load':{'set_load_kw':'active_power_kw'},
 'evse':{'set_charge_kw':'active_power_kw'},'hvac':{'set_load_kw':'active_power_kw'},
 'thermal_storage':{'dispatch_kw':'thermal_power_kw'},'pv':{'set_limit_fraction':'limit_fraction'},
 'ev':{'set_connected':'connected'},'inverter':{'set_enabled':'enabled'}}

class CapabilityPolicy:
    def __init__(self,manifest):
        from provisioning import validate_manifest,manifest_sha256
        self.manifest=validate_manifest(manifest);self.manifest_sha=manifest_sha256(manifest)
        self.assets={a['id']:a for a in self.manifest['plant']['assets']}
        self.points={(p['assetId'],p['property']):p for d in self.manifest['devices'] for p in d['points']}
        self.rows=[]
        for a in self.assets.values():
            for op,prop in OPERATIONS.get(a['kind'],{}).items():
                if (a['id'],prop) not in self.points:continue
                dependencies=self._dependencies(a,op)
                if any(k not in self.points for k in dependencies):continue
                item={'assetId':a['id'],'assetKind':a['kind'],'operation':op,'confirmationScope':'ASSET_POSTCONDITION_ONLY',
                      'observations':[self.points[k]['sourceId'] for k in dependencies],
                      'manifestSHA256':self.manifest_sha,'profile':PROFILE}
                item['capabilityId']=hashlib.sha256(canonical(item)).hexdigest();self.rows.append(item)
        self.sha256=hashlib.sha256(canonical(self.rows)).hexdigest()

    def _dependencies(self,a,op):
        ident=a['id'];deps=[(ident,OPERATIONS[a['kind']][op])]
        if a['kind']=='storage':
            deps.append((ident,'stored_kwh'))
            if a.get('inverterId'):deps.append((a['inverterId'],'enabled'))
        if a['kind']=='evse':deps.extend([(a['evId'],'connected'),(a['evId'],'stored_kwh')])
        if a['kind']=='hvac':deps.append((ident,'temperature_degC'))
        if a['kind']=='thermal_storage':deps.append((ident,'stored_kwh'))
        if a['kind']=='flexible_load':
            deps.extend((c['id'],'schedule_fraction') for c in self.assets.values() if c.get('controlledAssetId')==ident)
        if a['kind']=='pv':
            deps.extend([(ident,'active_power_kw'),(ident,'available_power_kw')])
            if a.get('inverterId'):deps.append((a['inverterId'],'enabled'))
        if a['kind']=='inverter':deps.extend((c['id'],'active_power_kw') for c in self.assets.values() if c.get('inverterId')==ident)
        if a['kind']=='ev':deps.extend((c['id'],'active_power_kw') for c in self.assets.values() if c.get('evId')==ident)
        if a['kind']=='thermal_storage':deps.append((ident,'active_power_kw'))
        return deps

    def describe(self):
        return {'profile':PROFILE,'policySHA256':self.sha256,'capabilities':deepcopy(self.rows),
                'denied':[{'assetId':a['id'],'reason':'SEPARATE_CONTACT_AND_RECLOSURE_QUALIFICATION_REQUIRED' if a['kind']=='breaker' else ('REQUIRED_READBACK_MAPPING_UNAVAILABLE' if OPERATIONS.get(a['kind']) else 'NO_REMOTE_OPERATION_IN_PROFILE')} for a in self.assets.values() if not any(r['assetId']==a['id'] for r in self.rows)],
                'authority':'EXACT_INDEPENDENT_OWNER_SIGNATURE_REQUIRED','mcpTool':'bacnet.dispatch',
                'completion':'FRESH_BACNET_READBACK_ONLY','domainAdmission':False,
                'nativeRepresentation':{'format':'OWL-S_1.1_RDF_XML','content':self.representation(),
                   'sha256':hashlib.sha256(self.representation().encode()).hexdigest(),'qualification':'STRUCTURAL_TEMPLATE_NOT_LIVE_CERTIFICATE_OR_REASONER_PROOF'}}

    def capability(self,command):
        row=next((r for r in self.rows if (r['assetId'],r['operation'])==(command.get('assetId'),command.get('operation'))),None)
        if not row:raise ValueError('Asset/operation not granted by configured capability profile')
        return row

    def expectations(self,command,observation):
        row=self.capability(command);a=self.assets[row['assetId']];kind=a['kind'];value=number(command['value'])
        def source(ident,prop):return self.points[(ident,prop)]['sourceId']
        def observed(ident,prop):return number(observation['values'][source(ident,prop)])
        if any(s not in observation['values'] for s in row['observations']):raise ValueError('Capability observations unavailable')
        params=a.get('parameters',{});dt=number(str(self.manifest['stepMs']))/number('3600000')
        if kind in {'ev','inverter'}:
            if value not in (0,1):raise ValueError('Binary capability value required')
        elif kind=='pv':
            if not 0<=value<=1:raise ValueError('Fraction capability envelope exceeded')
        elif abs(value)>number(params['rated_kw']) or (kind not in {'storage','thermal_storage'} and value<0):raise ValueError('Capability power envelope exceeded')
        if kind=='evse' and value>0:
            ev=self.assets[a['evId']];headroom=number(ev['parameters']['capacity_kwh'])*number(ev['parameters'].get('target_soc_fraction','1'))-observed(ev['id'],'stored_kwh')
            if observed(ev['id'],'connected')!=1 or value*number(params.get('charge_efficiency','1'))*dt>headroom:raise ValueError('EV session/capacity does not permit requested charge')
        if kind=='storage':
            stored=observed(a['id'],'stored_kwh');cap=number(params['capacity_kwh']);inv=self.assets.get(a.get('inverterId'));eta=number(inv['parameters'].get('efficiency','1')) if inv else number('1')
            if inv and (observed(inv['id'],'enabled')!=1 or abs(value)>number(inv['parameters']['rated_kw'])):raise ValueError('Inverter does not permit requested storage dispatch')
            if value>0 and value*dt/(number(params.get('discharge_efficiency','1'))*eta)>stored-cap*number(params.get('reserve_fraction','0')):raise ValueError('Storage reserve does not permit requested discharge')
            if value<0 and -value*dt*number(params.get('charge_efficiency','1'))*eta>cap*number(params.get('max_soc_fraction','1'))-stored:raise ValueError('Storage headroom does not permit requested charge')
        if kind=='thermal_storage':
            stored=observed(a['id'],'stored_kwh');available=stored*(1-number(params.get('standing_loss_per_hour','0'))*dt)
            if (value>0 and value*dt>available) or (value<0 and -value*dt>number(params['capacity_kwh'])-available):raise ValueError('Thermal store capacity does not permit requested dispatch')
        if kind=='hvac':
            temp=observed(a['id'],'temperature_degC');cap=number(params['thermal_capacity_kwh_per_degC']);leak=number(params['ua_kw_per_degC'])*(temp-number(params['ambient_degC']));direction=number(params.get('thermal_direction','1'))
            next_temp=temp+(direction*value*number(params['cop'])-leak)*dt/cap
            if not number(params['min_degC'])<=next_temp<=number(params['max_degC']):raise ValueError('Thermal envelope does not permit requested HVAC power')
        prop=OPERATIONS[kind][command['operation']];expected={source(a['id'],prop):value}
        if kind=='storage':expected[source(a['id'],prop)]=-value
        elif kind=='flexible_load':
            for c in self.assets.values():
                if c.get('controlledAssetId')==a['id']:expected[source(a['id'],prop)]*=observed(c['id'],'schedule_fraction')
        elif kind=='thermal_storage':
            expected[source(a['id'],'active_power_kw')]=-value/number(a['parameters'].get('charge_cop','1')) if value<0 else number('0')
        elif kind=='pv':
            inv=self.assets.get(a.get('inverterId'));eff=number(inv.get('parameters',{}).get('efficiency','1')) if inv else number('1')
            enabled=inv is None or observed(inv['id'],'enabled')==1
            limit=min(number(a['parameters']['rated_kw']),number(inv['parameters']['rated_kw'])) if inv else number(a['parameters']['rated_kw'])
            expected[source(a['id'],'active_power_kw')]=-min(observed(a['id'],'available_power_kw')*value*eff,limit) if enabled else number('0')
        elif kind in {'ev','inverter'} and value==0:
            link='evId' if kind=='ev' else 'inverterId'
            for c in self.assets.values():
                if c.get(link)==a['id']:expected[source(c['id'],'active_power_kw')]=number('0')
        return expected

    def readback_matches(self,command,values,expected):
        binary={self.points[(a['id'],prop)]['sourceId'] for a in self.assets.values()
                for prop in ('enabled','connected','closed') if (a['id'],prop) in self.points}
        for ident,value in expected.items():
            actual=number(values[ident]);target=number(value)
            if ident in binary:
                if actual!=target:return False
            elif abs(actual-target)>max(number('.00001'),abs(target)*number('.000002')):return False
        return True

    def representation(self):
        # Same OWL-S 1.1/delegated-grounding vocabulary as the domain's native
        # specialist representation; this is not historical WSDL grounding for A2A.
        rows=['<?xml version="1.0" encoding="UTF-8"?>',
          '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:service="http://www.daml.org/services/owl-s/1.1/Service.owl#" xmlns:profile="http://www.daml.org/services/owl-s/1.1/Profile.owl#" xmlns:process="http://www.daml.org/services/owl-s/1.1/Process.owl#" xmlns:re="urn:re:energy-infrastructure:vocabulary:1:">']
        for item in [*self.rows,{'capabilityId':self.sha256,'assetId':'qualified-native-readback','operation':'readback'}]:
            ident='urn:re:energy:bacnet:'+item['capabilityId'];label=escape(item['assetId']+':'+item['operation'])
            output='VerifiedNativeReadbackReceipt' if item['operation']=='readback' else 'PendingReadbackReceipt'
            tool='bacnet.readback' if item['operation']=='readback' else 'bacnet.dispatch'
            rows.extend([f'<service:Service rdf:about="{ident}"><service:presents rdf:resource="{ident}:profile"/><service:describedBy rdf:resource="{ident}:process"/><service:supports rdf:resource="{ident}:grounding"/><re:certificationState>UNQUALIFIED_LIVE_BINDING</re:certificationState></service:Service>',
              f'<profile:Profile rdf:about="{ident}:profile"><profile:serviceName>{label}</profile:serviceName><profile:textDescription>Configured nominal asset postcondition only; independent owner signature and fresh native readback required. Discovery grants no permission.</profile:textDescription></profile:Profile>',
              f'<process:AtomicProcess rdf:about="{ident}:process"><process:hasInput rdf:resource="{ident}:input"/><process:hasOutput rdf:resource="{ident}:output"/></process:AtomicProcess>',
              f'<process:Input rdf:about="{ident}:input"><process:parameterType rdf:datatype="http://www.w3.org/2001/XMLSchema#anyURI">urn:re:energy:IndependentlyAuthorizedTaskContext</process:parameterType></process:Input>',
              f'<process:Output rdf:about="{ident}:output"><process:parameterType rdf:datatype="http://www.w3.org/2001/XMLSchema#anyURI">urn:re:energy:{output}</process:parameterType></process:Output>',
              f'<re:DelegatedIntegrationGrounding rdf:about="{ident}:grounding"><re:mcpTool>{tool}</re:mcpTool><re:permittedAdapter>MCP</re:permittedAdapter><re:permittedAdapter>A2A_GATEWAY_TASK_MAPPING</re:permittedAdapter><re:policySHA256>{self.sha256}</re:policySHA256></re:DelegatedIntegrationGrounding>'])
        rows.append('</rdf:RDF>');return '\n'.join(rows)+'\n'
