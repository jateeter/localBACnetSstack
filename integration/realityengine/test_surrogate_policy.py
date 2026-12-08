from pathlib import Path
import json
import shutil
import tempfile
import unittest
from surrogate_policy import ROOT,verify


class SurrogatePolicyTests(unittest.TestCase):
    def fixture(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name)
        for rel in ['integration/realityengine/fsgim-surrogate-policy.json','src/bacnet/bacenum.h','integration/realityengine/asset-model-contract.json','integration/realityengine/btm_simulator.py','integration/realityengine/asset_models.py']:
            p=root/rel;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/rel,p)
        return root

    def mutate(self,root,change):
        p=root/'integration/realityengine/fsgim-surrogate-policy.json';d=json.loads(p.read_text());change(d);p.write_text(json.dumps(d))

    def test_actual_object_definitions_and_all_simulator_kinds(self):
        result=verify();self.assertEqual(result['surrogateFamilies'],10);self.assertEqual(result['simulatorKinds'],16)
        self.assertFalse(result['formalFsgimRequired']);self.assertFalse(result['fullCoverageQualified'])

    def test_wrong_object_identifier_refused(self):
        root=self.fixture();self.mutate(root,lambda p:p['objectAndPropertyIdentifiers'].update(PROP_PRESENT_VALUE=999))
        with self.assertRaises(ValueError):verify(root)

    def test_missing_family_or_promoted_coverage_refused(self):
        root=self.fixture();self.mutate(root,lambda p:p['families'].pop())
        with self.assertRaises(ValueError):verify(root)
        root=self.fixture();self.mutate(root,lambda p:p.update(completeSurrogateCoverageVerified=True))
        with self.assertRaises(ValueError):verify(root)

    def test_changed_definition_source_refused(self):
        root=self.fixture();(root/'src/bacnet/bacenum.h').write_text('changed')
        with self.assertRaises(ValueError):verify(root)


if __name__=='__main__':unittest.main()
