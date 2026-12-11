"""Generic research launch invariants before any guest exists."""
import json
from hashlib import sha256
from unittest import TestCase
from uuid import uuid4

from research.experiments.research_environment import DatasetHandle, ExecutionBudget, ResearchEnvironment
from research.experiments.research_python import check_approved_research_launch, research_python_packet
from research.experiments.workspace import ExperimentalWorkspace
from research.kernel import fingerprint


class ResearchPythonPacketTests(TestCase):
    def setUp(self):
        w,p,d,v=(uuid4() for _ in range(4))
        self.public=b'{"features":[1,2]}'
        self.data=DatasetHandle(w,p,d,v,sha256(self.public).hexdigest(),"c"*64,len(self.public),
                                "application/json","development_features")
        self.env=ResearchEnvironment(w,p,"docker.io/library/python@sha256:"+"a"*64,
            resources=ExecutionBudget(wall_seconds=20,max_capture_bytes=1024),datasets=(self.data,))
        self.manifest=ExperimentalWorkspace.model_validate({
            "entrypoint":"main.py","files":[
                {"path":"main.py","kind":"source","content":"print(1)"},
                {"path":"test_main.py","kind":"test","content":"assert False"},
            ],"metric":"MAE","baseline":"fixed","acceptance_criterion":"lower","representative_inputs":"public features",
        }).manifest()
        self.profile={"contract_sha256":"f"*64,"execution_adapter":"research-python-v1",
                      "runtime_version":"0.8.4","image_digest":self.env.image_digest,
                      "environment_sha256":self.env.environment_sha256,
                      "workspace_manifest_sha256":fingerprint(self.manifest),"max_seconds":20,
                      "max_memory_mib":256,"max_disk_mib":128,"max_cpus":1,"max_output_bytes":1024}
        self.args={"expected_version":self.manifest["version_sha256"],"environment":self.env,
                   "approved_environment_sha256":self.env.environment_sha256,"input_bytes":self.public,
                   "dataset_id":d,"version_id":v,"schema_sha256":"c"*64}

    def test_public_packet_pins_version_and_keeps_test_inert(self):
        packet,proof=research_python_packet(self.manifest,**self.args)
        self.assertEqual(json.loads(packet)["files"],[["main.py","print(1)"]])
        self.assertEqual(proof["dataset_version_id"],str(self.data.version_id))
        self.assertEqual(proof["input_sha256"],sha256(self.public).hexdigest())

    def test_wrong_bytes_or_dataset_id_do_not_enter_guest(self):
        for bad in ({"version_id":uuid4()},{"dataset_id":uuid4()},{"input_bytes":b'{"features":[4,5]}'},
                    {"schema_sha256":"d"*64}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                research_python_packet(self.manifest,**(self.args|bad))

    def test_declared_caps_must_match_independent_approval(self):
        self.assertEqual(check_approved_research_launch(self.profile,
            manifest=self.manifest,environment=self.env,runtime_version="0.8.4"),"f"*64)
        with self.assertRaises(PermissionError):
            check_approved_research_launch(self.profile|{"max_output_bytes":2048},
                manifest=self.manifest,environment=self.env,runtime_version="0.8.4")
