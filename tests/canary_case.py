"""Pinned offline analyst research in PostgreSQL."""
from types import SimpleNamespace
from unittest.mock import Mock

from alpha_research.expressions.validator import regular_operator_names
from alpha_research.state.sealed import is_sealed_state
from alpha_research.workflows.regular.canary import assessment as a
from alpha_research.workflows.regular.canary.service import FIELD, EXPRESSION, DATASET
from tests.catalog_case import CatalogCase
from tests.postgresql_instance import checkpoint_evidence, offline_checkpoints


class CanaryCase(CatalogCase):
    def setUp(self):
        super().setUp()
        self.operators = [{"name": definition.split("(")[0],"scope":["REGULAR"],"definition":definition}
                          for definition in ("rank(x)", "ts_mean(x,d)", "ts_zscore(x,d)", "ts_delta(x,d)")]
        self.field = dict(id=FIELD,type="MATRIX",description="Analyst EBITDA revision ratio",dataset=DATASET,coverage=.2657)
        self.settings_input = {"instrumentType":"EQUITY","region":"USA","delay":1,"universe":"TOP3000","testPeriod":"P0Y0M"}
        self.details = {"type":"REGULAR","id":"TESTALPHA","regular":{"code":EXPRESSION},"settings":self.settings_input,
                        "is":{"sharpe":.1,"checks":[{"name":key,"result":"FAIL"} for key in ("CONCENTRATED_WEIGHT","HIGH_TURNOVER","LOW_SHARPE")]}}
        self.record = {"schema":{"name":"coverage","properties":[{"name":"date","type":"date"},{"name":"instruments","type":"integer"}]},
                       "records":[["2026-11-01",240],["2026-11-02",260],["2026-11-03",None]]}

    def save(self, data):
        return checkpoint_evidence(data=data)["data"]

    def immutable(self, **changes):
        journal = self.enterContext(offline_checkpoints(self.dsn,self.admin))
        item = {"request":{"research_id":"review"},"status":"completed","mode":"offline_mock","evidence":self.details}
        journal.save(item)
        edited = journal.read("review")
        edited["evidence"].update(changes)
        self.assertFalse(is_sealed_state(edited))
        self.assertEqual(journal.read("review"),item)

    def static(self, field=None, ops=None, smooth=False):
        row=field or self.field
        rows=self.save({"fields":[row],"ops":self.operators if ops is None else ops})
        return a._static_expression(row["id"],rows["fields"],rows["ops"],regular_operator_names(rows["ops"]),smoothing=smooth)

    def alternative(self,coverage=.2658):
        alt = dict(self.field,id="increase_revision_count_ebitda_q1",description="Upward EBITDA revision count",coverage=coverage)
        return dict(field_id=alt["id"],description=alt["description"],catalog_facts=alt,
                    coverage_delta_vs_source=round(coverage-.2657,6),ready_for_simulation=False,
                    same_measure_as_source_observed=False,semantics=a._semantic_facts(alt["id"],alt["description"]),
                    candidate_expressions=[self.static(alt,smooth=flag) for flag in (False,True)])

    def observe(self, *, names=("coverage",), index=200, record=200):
        def request(method, path):
            self.assertEqual(method,"GET")
            if path.endswith("/recordsets"):
                data,status={"count":len(names),"results":[dict(name=k) for k in names]},index
            elif "/recordsets/" in path:
                data,status=self.record,record
            else:
                data,status=self.details,200
            return SimpleNamespace(status_code=status,json=lambda:data)
        self.transport=Mock()
        self.transport.request.side_effect=request
        return self.save(a.observe(self.transport,self.details["id"]))
