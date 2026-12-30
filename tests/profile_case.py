"""Profile preview, authorization and retained evidence under independent database roles."""
from uuid import uuid4

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.agents.registry import bundled_registry_path, load_registry
from alpha_research.application.database import database_scope
from alpha_research.application.task_composition import open_database_profiles
from alpha_research.config import default_config
from alpha_research.domain.task_execution import ExecutionGrant,TaskStorageError
from alpha_research.state.postgresql.knowledge import KnowledgeStore
from alpha_research.state.postgresql.profiles import ProfileStore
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
        resources = self.enterContext(database_scope(self.env))
        binding = resources.binding
        db, reader = resources.role("PROFILE"), resources.role("TASK_READ")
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
