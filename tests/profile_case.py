"""Profile preview, authorization and retained evidence under independent database roles."""
from contextlib import closing
from uuid import uuid4

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.agents.registry import bundled_registry_path, load_registry
from alpha_research.application.database import open_database
from alpha_research.application.task_composition import open_database_profiles
from alpha_research.config import default_config
from alpha_research.domain.task_execution import ExecutionGrant,TaskStorageError
from alpha_research.state.postgresql.knowledge import KnowledgeStore
from alpha_research.state.postgresql.profiles import ProfileStore
from types import SimpleNamespace
from alpha_research.workflows.regular import semantic_field_plan as packets
from alpha_research.workflows.regular.semantic_contracts import DATASET_ATTRIBUTES,FIELD_ATTRIBUTES,stable_semantic_inputs
from tests.postgresql_instance import checkpoint_evidence
from tests.catalog_case import CatalogCase,FIELDS
from tests.profile_request_fixture import payload


class ProfileCase(CatalogCase):
    def setUp(self):
        super().setUp()
        self.env["ALPHA_RESEARCH_DB_PROFILE_DSN"]=self.dsn+" user=task_profile"
        self.snapshot={"config":default_config(),"registry":load_registry(bundled_registry_path())}
        self.scope=dict(region="USA",delay=1,universe="TOP")
        self.workspace=uuid4()
        self.invocations=[]
        self.profiles=self.enterContext(open_database_profiles(environment=self.env))
        self.fields=self.client.data["/data-fields"]
        self.fields[0]["description"]="Synthetic earnings"

    def directory(self, *, writable=True):
        binding,db=open_database("PROFILE",self.env)
        self.enterContext(closing(db))
        _,reader=open_database("TASK_READ",self.env)
        self.enterContext(closing(reader))
        self.repo=KnowledgeStore(reader,binding,db if writable else None)
        self.source=ProfileStore(db,binding)
        return self.repo

    def partition(self,*,datasets=False):
        with self.source.planning(uuid4().hex) as source:
            row=source.current(self.scope) if datasets else source.fields(self.scope,"demo")
        row["evidence"]["retained"]=True
        return dict(row,scope=self.scope,observed_at=row["evidence"]["observed_at"],dataset={"id":"demo"})

    def preview(self, *, seed=True, **changes):
        if seed:self.seed()
        self.payload=payload(**dict({"universe":"TOP","stages":["field_semantics"]},**changes))
        self.plan=self.profiles.preview(self.payload,self.snapshot)
        self.auth=dict(workflow="data_cognition",operation_id=self.payload["operation_id"],
                       profile_plan_id=self.payload["operation_id"],allow_model_call=True,
                       accept_partial=False,lead="codex",executor="codex",plan_sha256=self.plan["plan_sha256"])
        return self.plan

    def accept(self,**changes):
        return self.profiles.accept({**self.auth,**changes},self.snapshot,self.workspace)

    def activate(self):
        self.running=self.writer.prepare(self.claim(self.accept()),self.lease,process_id=101)
        self.grant=ExecutionGrant.from_session(self.running,self.lease)
        self.assertEqual(self.occupied(),0)

    def decide(self,request,call_id):
        self.invocations.append((request,call_id))
        return ProviderResponse.create({"claims":[{"axis":"economic_object","statement":"Expected earnings",
            "support_member_ids":["z"],"limitations":"Inferred only"}],"limitations":[]},
            usage={"input_tokens":50,"output_tokens":30})

    def build(self, *,invoke=None,stop=lambda:None):
        return self.profiles.run(self.grant,self.auth["plan_sha256"],self.snapshot,invoke=invoke or self.decide,check_stop=stop)

    def execute(self,**changes):
        self.preview(**changes)
        self.activate()
        result=self.build()
        self.closed=self.writer.close(self.running,self.lease,receipt=self.receipt(self.running))
        self.assertEqual(self.closed["status"],"completed")
        return result

    def reuse(self, change=None):
        self.assertEqual(self.execute()["model_calls"],1)
        if change:
            change(self.fields)
            self.refresh(FIELDS)
        second=self.execute(seed=False)
        self.assertEqual(second["model_calls"],0,second)
        self.assertEqual(len(self.invocations),1)
        return second

    def stale(self):
        self.preview()
        self.fields[0]["description"]="Revised definition"
        self.refresh(FIELDS)
        with self.assertRaises(TaskStorageError) as stale:
            self.accept()
        self.assertEqual(stale.exception.code,"TASK_CHANGED")
        self.assertFalse(self.invocations)

    def stopped(self):
        self.preview()
        self.activate()
        def halt():
            raise InterruptedError("stopped")
        with self.assertRaises(InterruptedError):
            self.build(stop=halt)
        self.assertFalse(self.invocations)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.model_call WHERE account_id=%s"),0)

    def inputs(self, count=10):
        return checkpoint_evidence(dataset_id="analyst",scope=self.scope,
            dataset_description="Analyst earnings forecasts and revisions",
            fields=[{"id": f"f{i}", "type": "MATRIX", "description": f"Earnings forecast {i}",
                "units": "USD"} for i in range(count)])

    def profile(self):
        return {"fields":decision("analyze_field_semantics",self.inputs(3)).decision["fields"]}

    def dependency(self, inputs, field="f0", dataset=None, account=None):
        saved=stable_semantic_inputs(inputs)
        request=packets._request(saved,dataset or {"interpretation":"Forecast"},
                                 [item["id"] for item in saved["fields"]],0)
        return packets._key(account or self.namespace,packets._dependency(request,field))

    def packing(self,count):
        data=self.inputs(count)
        source=[row["id"] for row in data["fields"]]
        plan=packets._entries(data,{}, {},None,packing=packets.FIXED_PACKING)
        self.assertEqual([f for p in plan for f in p["field_ids"]],source)
        self.assertEqual(len(plan),(count+9)//10)
        cached=packets._entries(data,{},dict.fromkeys(source,{"hit":True}),None,packing=packets.FIXED_PACKING)
        self.assertEqual(len(cached),count)
        self.assertTrue(all(p["kind"]=="cached" for p in cached))


def decision(task, request, **kwargs):
    if task == "analyze_dataset_semantics":
        response = {"dataset": {"description_excerpt": "Analyst earnings forecasts",
                    "interpretation": "Expected earnings", "uncertainties": ["Publication lag unknown"],
                    "attributes": {key: None for key in DATASET_ATTRIBUTES}}}
    else:
        response = {"fields": [{"field_id": row["id"], "description_excerpt": row["description"],
                     "semantic_role": "expectation", "signal_use": "signal",
                     "interpretation": "Forecast level", "uncertainties": ["Horizon unknown"],
                     "attributes": {**dict.fromkeys(FIELD_ATTRIBUTES),
                                    "unit": {"value": row["units"], "source_key": "units"}}}
                    for row in request["fields"]]}
    return SimpleNamespace(decision=response, call_id=task + str(request.get("round_index", 0)),
                           identity=SimpleNamespace(session_id="test-session"))
