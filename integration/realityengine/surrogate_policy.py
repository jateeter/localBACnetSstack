"""Verify the owner-selected BACnet surrogate against actual stack definitions."""
import hashlib
import json
from pathlib import Path
import re
from btm_simulator import KINDS

ROOT=Path(__file__).resolve().parents[2]


def verify(root=ROOT):
    root=Path(root);policy=json.loads((root/'integration/realityengine/fsgim-surrogate-policy.json').read_text())
    if (policy['workingCoverageAuthority']!='BACNET_AS_FSGIM_SURROGATE'
            or policy['formalFsgimTextRequiredForCurrentWork'] is not False
            or policy['formalFsgimEquivalenceClaimed'] is not False
            or policy['completeSurrogateCoverageVerified'] is not False or policy['domainAdmission'] is not False):
        raise ValueError('Working surrogate scope cannot grant formal equivalence or admission')
    raw=(root/policy['schemaSource']).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=policy['schemaSourceSHA256']:raise ValueError('BACnet definition source changed')
    for name,value in policy['objectAndPropertyIdentifiers'].items():
        found=re.search(r'\b'+re.escape(name)+r'\s*=\s*(\d+)',raw.decode())
        if not found or int(found.group(1))!=value:raise ValueError('BACnet identifier mapping differs: '+name)
    families=policy['families']
    if len({x['id'] for x in families})!=len(families):raise ValueError('Duplicate surrogate family')
    covered=[kind for row in families for kind in row['simulatorKinds']]
    if set(covered)!=KINDS or len(covered)!=len(KINDS):raise ValueError('Every implemented simulator kind needs one surrogate disposition')
    if any(x['fullFamilyQualified'] is not False for x in families):raise ValueError('Coverage policy is not execution qualification')
    if 'modelContract' in policy:
        contract_path=root/policy['modelContract']['path']
        if hashlib.sha256(contract_path.read_bytes()).hexdigest()!=policy['modelContract']['sha256']:raise ValueError('Model contract changed')
        contract=json.loads(contract_path.read_text())
        if {x['kind'] for x in contract['templates']}!=KINDS or any(x['fullStandardsClassQualified'] for x in contract['templates']):raise ValueError('Model scope differs')
        for name,pin in contract['modelSourceSHA256'].items():
            if hashlib.sha256((root/'integration/realityengine'/name).read_bytes()).hexdigest()!=pin:raise ValueError('Model implementation changed')
    return {'result':'PASS','surrogateFamilies':len(families),'simulatorKinds':len(covered),
            'formalFsgimRequired':False,'formalEquivalenceClaimed':False,'fullCoverageQualified':False}


if __name__=='__main__':print(json.dumps(verify(),indent=2))
