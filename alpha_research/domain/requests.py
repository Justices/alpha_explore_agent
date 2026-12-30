"""Immutable research requests, independent of CLI arguments and adapters."""

from dataclasses import dataclass, asdict
from typing import ClassVar
from alpha_research.domain.research_goal import validate_goal
from alpha_research.domain.field_selection import validate_missing_probes, validate_selection


MAX_NATIVE_ITERATIONS = 20


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(label + " is required")


def _budget(value, label, maximum=None):
    if type(value) is not int or value < 1 or (maximum is not None and value > maximum):
        raise ValueError(label + " is outside the research budget")


def regular_datasets(values):
    """Keep input order. An explicit empty or ambiguous scope must never mean all Datasets."""
    if not isinstance(values, (list, tuple)) or not values:
        raise ValueError("Dataset selection must be a nonempty sequence or omitted")
    for value in values:
        _text(value, "Dataset")
        if "\x00" in value:
            raise ValueError("Invalid Dataset")
    ids = tuple(value.strip() for value in values)
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate Dataset")
    return ids


@dataclass(frozen=True)
class RegularRequest:
    objective: str
    region: str
    dataset_ids: tuple[str, ...] | None = None
    category: str | None = None
    delay: int | None = 1
    universe: str | None = None
    max_batches: int | None = None
    ppa_profile: bool = False
    mode: str = "campaign"
    diagnosis_id: str | None = None
    remedy_id: str | None = None
    allow_remedy_round_overrun: bool = False
    max_simulations: int | None = None
    continuous: bool = False
    prestudy_offset: int | None = None
    prestudy_count: int | None = None
    prestudy_fields: tuple | None = None
    missing_probes: tuple | None = None
    optimize_selected: bool = False
    goal_criteria: dict | None = None
    workflow: ClassVar[str] = "regular"

    def __post_init__(self):
        _text(self.objective, "objective")
        if self.goal_criteria is not None:
            if self.mode == "field_prestudy":
                raise ValueError("Field prestudy cannot accept a research goal")
            goal = validate_goal(self.goal_criteria, optimize_selected=self.optimize_selected)
            object.__setattr__(self, "goal_criteria", goal)
        _text(self.region, "Region")
        if self.delay is not None and (type(self.delay) is not int or self.delay != 1):
            raise ValueError("Regular research requires Delay 1")
        if self.dataset_ids is not None:
            object.__setattr__(self, "dataset_ids", regular_datasets(self.dataset_ids))
        if self.mode not in {"campaign", "case", "batch", "field_prestudy"}:
            raise ValueError("unsupported Regular research mode")
        if self.max_batches is not None:
            _budget(self.max_batches, "batch limit")
        if self.max_simulations is not None:
            _budget(self.max_simulations, "simulation expression limit")
        if self.mode == "case" and self.max_batches is None:
            raise ValueError("a bounded case requires its batch limit")
        if (
            self.mode != "campaign"
            and self.dataset_ids is not None
            and len(self.dataset_ids) != 1
        ):
            raise ValueError("a Regular batch or case has one optional Dataset")
        if any(
            type(value) is not bool
            for value in (self.ppa_profile, self.allow_remedy_round_overrun, self.continuous)
        ):
            raise ValueError("research profile flags must be boolean")
        if self.mode == "field_prestudy":
            _text(self.universe, "Universe")
            if (self.delay != 1 or not self.dataset_ids or len(self.dataset_ids) != 1
                    or self.ppa_profile or self.diagnosis_id or self.remedy_id
                    or self.allow_remedy_round_overrun or self.continuous
                    or self.max_batches != 1):
                raise ValueError("field prestudy requires one exact scope and a bounded field selection")
            object.__setattr__(self, "prestudy_fields", validate_selection(self.prestudy_offset, self.prestudy_count, self.prestudy_fields))
            _budget(self.max_simulations, "diagnostic expression limit", 1200)
            object.__setattr__(self, "missing_probes", validate_missing_probes(
                self.missing_probes, self.prestudy_fields, self.max_simulations))
        elif any(value is not None for value in (self.prestudy_offset, self.prestudy_count,
                                                   self.prestudy_fields, self.missing_probes)):
            raise ValueError("field selection belongs to diagnostic-only research")
        if type(self.optimize_selected) is not bool or (self.optimize_selected and (self.mode != "campaign" or self.continuous)):
            raise ValueError("Dataset optimization requires a bounded Campaign")
        if self.continuous and self.mode != "campaign":
            raise ValueError("continuous research requires a Campaign")

    def campaign_arguments(self):
        return {
            key: value
            for key, value in request_record(self).items()
            if key
            in {
                "objective", "goal_criteria",
                "region",
                "dataset_ids",
                "category",
                "delay",
                "universe",
                "max_batches",
                "ppa_profile",
                "max_simulations",
                "continuous", "optimize_selected",
            }
            and not (key == "max_simulations" and value is None)
            and not (key in ("continuous", "optimize_selected") and value is False)
        }


@dataclass(frozen=True)
class SuperRequest:
    objective: str
    region: str
    delay: int | None = None
    max_iterations: int = 1
    goal_criteria: dict | None = None
    workflow: ClassVar[str] = "super"

    def __post_init__(self):
        _text(self.objective, "objective")
        if self.goal_criteria is not None:
            object.__setattr__(self, "goal_criteria", validate_goal(self.goal_criteria))
        _text(self.region, "Region")
        _budget(self.max_iterations, "iteration limit", MAX_NATIVE_ITERATIONS)
        if self.delay is not None and (type(self.delay) is not int or self.delay < 0):
            raise ValueError("Super Delay is invalid")


@dataclass(frozen=True)
class OptimizationRequest:
    objective: str
    source_alpha_id: str
    region: str | None = None
    max_iterations: int = 1
    goal_criteria: dict | None = None
    workflow: ClassVar[str] = "optimization"

    def __post_init__(self):
        _text(self.objective, "objective")
        if self.goal_criteria is not None:
            object.__setattr__(self, "goal_criteria", validate_goal(self.goal_criteria))
        _text(self.source_alpha_id, "source Alpha")
        _budget(self.max_iterations, "iteration limit", MAX_NATIVE_ITERATIONS)
        if self.region is not None:
            _text(self.region, "Region")


ResearchRequest = RegularRequest | SuperRequest | OptimizationRequest


def comparable_research_request(record):
    """Compare resolved research inputs without changing execution order or replay evidence."""
    values = {key: value.strip() if isinstance(value, str) else value for key, value in record.items()}
    if values["workflow"] == "regular":
        if values.get("delay") is None:
            values["delay"] = 1
        if values.get("dataset_ids"):
            values["dataset_ids"] = sorted(item.strip() for item in values["dataset_ids"])
    return values


def request_record(request: ResearchRequest):
    values = asdict(request)
    if request.goal_criteria is None:
        values.pop("goal_criteria")
    if isinstance(request, RegularRequest) and request.dataset_ids is not None:
        values["dataset_ids"] = list(request.dataset_ids)
    if isinstance(request, RegularRequest) and request.prestudy_fields is None:
        values.pop("prestudy_fields")
    elif isinstance(request, RegularRequest):
        values["prestudy_fields"] = [list(ref) for ref in request.prestudy_fields]
    if isinstance(request, RegularRequest):
        if request.missing_probes is None:
            values.pop("missing_probes")
        else:
            values["missing_probes"] = list(request.missing_probes)
    if isinstance(request, RegularRequest) and request.mode != "field_prestudy":
        values.pop("prestudy_offset")
        values.pop("prestudy_count")
    return {"workflow": request.workflow, **values}
