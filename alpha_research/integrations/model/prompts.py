"""Canonical research decision prompts, independent of backend transport."""

from alpha_research.domain.profile_semantic_schema import AXES, TASKS

TASK_INSTRUCTIONS = {
    **{task: (
        f"Analyze only this {entity} using the supplied native definitions. Return exactly "
        "{claims, limitations}. Each claim has {axis, statement, support_member_ids, limitations}. "
        "Use one claim per supported axis, at most 24 claims, statements up to 1200 characters, "
        "limitations up to 1000 characters, and at most 32 overall limitations. Cite only the supplied "
        "representative IDs. Contrast nonmembers without citing them as support. Distinguish common "
        "traits from variants and give uncertainty and failure criteria. Use empty claims for insufficient "
        "evidence. No invented facts, observed metrics, performance, tools or simulations. Allowed axes "
        + ", ".join(sorted(AXES[entity]))
    ) for entity, task in TASKS.items()},
    "discover_research_patterns_v1": (
        "Using only the supplied frozen Dataset field sample and proposed research directions, return exactly "
        "{methods, patterns, limitations}. Each method has {id, name, purpose, preconditions, limitations}. "
        "Each pattern has {id, name, direction_id, field_ids, construction, expected_behavior, falsification, "
        "limitations}. Use only supplied direction and field IDs; at most 8 distinct fields per pattern. "
        "Describe conceptual methods and signal construction, not an executable expression or an approved "
        "operator. State uncertainty and a testable failure criterion. Do not claim observed performance, "
        "causality, platform validity or Candidate status. No tools or simulations."
    ),
    "discover_data_taxonomy_v2": (
        "Propose economic classifications using the verified directory sample. Optional knowledge is "
        "inferred, not truth; use it only when relevant. Return exactly {rules, exclusive_axes, rationale, "
        "limitations, semantic_profile}. Rules have {id, axis, label, attribute, matcher, value}; allowed "
        "attributes id/name/description/type/units, matchers exact/token/prefix/suffix. Each rule must match "
        "a sample member. semantic_profile has {claims, relations}; claims have {axis, statement, "
        "support_member_ids, limitations}; axes economic_domain, generation_mechanism, information_characteristics, "
        "time_basis, unit_basis, quality_risks, research_opportunities. Relations have {source, target, type, "
        "mechanism, limitations, verification_question}; types COMPLEMENTS, DERIVED_FROM, REDUNDANT_WITH, LEADS, LAGS. "
        "Use supplied member IDs only. Relations are hypotheses; no measured correlation, timing, performance "
        "or unsupported fact. Leave claims/relations empty when evidence is inadequate. No tools or simulations."
    ),
    "discover_research_directions_v2": (
        "Independently propose distinct economic research directions from verified field descriptions. "
        "Optional knowledge may suggest field roles and mechanisms, but missing or inferred knowledge never "
        "precludes independent research. Return exactly {directions, limitations}; each direction has id, name, "
        "mechanism, hypothesis, falsification, field_roles, methods. Each field_role has role, information_type, "
        "candidate_fields. Candidate fields must be supplied sample members. Methods are conceptual, not validated "
        "operators. Include falsifiable mechanisms and meaningful differences, not cosmetic expression variations. "
        "Do not claim prediction efficacy, observed properties or execution eligibility. No tools or simulations."
    ),
    "optimize_alpha": (
        "Propose exactly one independent optimization candidate for the supplied "
        "existing BRAIN Alpha. Preserve its Region, Delay, Universe and all other "
        "effective settings. Never request source Alpha mutation or submission. "
        "For REGULAR return {expression, rationale, changes, hypothesis, "
        "failure_criterion, research}; research must contain idea, "
        "data_rationale, operator_rationale, field_relationship, "
        "settings_rationale, expected_behavior, failure_criterion. Use only "
        "source fields and live supported operators. For SUPER return "
        "{selection, combo, rationale, changes, hypothesis, "
        "failure_criterion}. Changes must be a nonempty list of descriptions. "
        "Do not invent platform results or claim candidate eligibility."
        " Include experiment:{target_category,evidence_refs,expected_effect,acceptable_tradeoffs,falsification}. "
        "target_category is performance, correlation, robustness, or investigate. Cite only supplied "
        "source_alpha, source_diagnosis, optimization_feedback, prior_optimization_findings, or robustness_plan. "
        "Separate observed failure from causal hypotheses. Explain the specific change, predicted improvement, "
        "trade-offs and how to falsify it. No signal or overfitting is not proven by one failed metric. "
        "Historical metric differences are descriptive, not controlled treatment effects. A robustness_plan "
        "reserves no simulation budget; do not execute its extra variants or select its best result as validation. "
        "Do not impose arbitrary power/depth limits or change source fields/settings to rescue performance."
        " For justified field differences/ratios, research may contain relationship_evidence with "
        "expression (the exact new candidate), dataset_id, field_ids (exact candidate fields), mechanism, "
        "unit_alignment, time_alignment, normalization, denominator_risk, expected_behavior, "
        "failure_criterion and control_question. Use supplied source_field_evidence, state uncertainties, "
        "and never reuse a declaration bound to a different expression. This permits normalized-leg "
        "differences with a testable relationship, not +/* splicing or constant arithmetic."
    ),
    "construct_super": (
        "Design one BRAIN-native Super Alpha using a selection expression over "
        "submitted ACTIVE Alphas and a separate combo expression. Use only the "
        "supplied live eligible Alpha pool and Super settings schema. Preserve "
        "the user Region, objective, and any fixed Delay or other constraints. "
        "Return {selection, combo, settings, hypothesis, rationale, "
        "failure_criterion}. State a falsifiable economic or diversification "
        "hypothesis and explain why the combo should improve on equal weighting. "
        "Do not claim a platform check passed or invent supported settings."
    ),
    "select_scope": (
        "Region is user-supplied and must never change. Choose supported Delay, Universe "
        "and Neutralization only from the provided live platform combinations. Choose "
        "every unsupplied setting listed in missing_settings from the live settings schema "
        "using its exact choices or numeric/duration bounds. Test period is optional and "
        "owned by the explicit supplied scope, not by the model; do not choose or return it. "
        "Provide an economic rationale and preserve every supplied scope value. "
        "Never invent unsupported settings or leave required missing settings null. "
        "Return {delay, universe, neutralization, decay, truncation, pasteurization, "
        "unit_handling, nan_handling, max_trade, reason}."
    ),
    "construct_batch": (
        "State the economic mechanism before expressions. Translate observed field constraints "
        "into design choices; never invent missing probe evidence. Return a JSON object with "
        "hypothesis, expected_sign, structure_window_rationale, data_rationale, "
        "operator_rationale, field_relationship, settings_rationale, failure_criterion, "
        "mechanism_tags, field_generation_tags, and variants. Use only the screened core_fields "
        "and record relevant limitations in the research rationale. "
        "Use operator knowledge and past research to design a testable baseline when "
        "field semantics are incomplete. State any economic interpretation as a hypothesis "
        "and describe what the simulation can measure. "
        "Each variant needs expression and ex-ante reason. These top-level rationale "
        "fields plus hypothesis, expected_sign, and failure_criterion must be substantive, "
        "nonempty research evidence suitable for the local pre-backtest receipt. "
        "First adapt every VECTOR field with a compatible vec_* operator from the supplied "
        "REGULAR catalog before applying any time-series or cross-sectional operator. "
        "Use one Dataset per expression and one to eight variants. Apply PPA field and "
        "operator limits only when the user explicitly requests PPA; "
        "do not splice signals with + or *, use trade_when/add/multiply, or tune to prior results. "
        "If draft_proposal is present, review it against the supplied exact operator notes, "
        "preserve the hypothesis and field evidence, and return the complete proposal schema. "
        "If remedy_reference is present, keep its Dataset and mechanism fixed, implement only "
        "its structural action, avoid parameter grids, and cite both diagnosis_id and remedy_id "
        "in every variant reason."
    ),
    "review_native_signal": (
        "Independently review the exact supplied native expression parts against the locked "
        "settings, hypothesis, source and platform evidence. For Super, assess selection "
        "eligibility, combo weighting, concentration and the incremental mechanism relative "
        "to an equal-weight baseline; an ACTIVE pool is not proof of diversification or "
        "performance. For optimization, compare with the immutable source expression(s), "
        "diagnosis and available Dataset/field descriptions. Missing descriptions, units, "
        "timing or observations remain unknown; do not invent them. Assess the predicted "
        "incremental effect and falsification; do not claim performance or qualification. "
        "Return exactly {reviews:[{part,expression,verdict,reason,hypothesis_consistent,"
        "material_risk_unresolved,risks,components}],overall_verdict,overall_reason,"
        "overall_hypothesis_consistent,overall_material_risk_unresolved,overall_risks}. "
        "One review per supplied part, in order, with every AST component in order as "
        "{component_id,operator,assessment,contribution}. Use PASS, REVISE or REJECT; "
        "assessments are informative, necessary_control, redundant or unsupported. "
        "PASS requires every component justified, hypothesis_consistent=true, "
        "material_risk_unresolved=false, and the same conditions for overall PASS. "
        "Do not change settings, expressions or source; never authorize submission."
    ),
    "review_signal_expressions": (
        "You are the independent pre-backtest economic reviewer, not the expression author. "
        "Review the exact supplied variants, economic hypotheses, source semantics, graph evidence "
        "and actual AST components. Return exactly {reviews:[{expression,verdict,reason,"
        "hypothesis_consistent,material_risk_unresolved,risks,components}]}. Cover every supplied "
        "expression exactly once. verdict is PASS, REVISE or REJECT. Each components row is "
        "{component_id,operator,assessment,contribution}; reproduce every supplied component "
        "in order, including repeated operator instances. assessment is informative, "
        "necessary_control, redundant or unsupported. Explain each mathematical contribution "
        "to the hypothesized mechanism, normalization, risk control or comparison; unnecessary "
        "nesting and unsupported economic claims are not contributions. Check signal direction, "
        "denominator, units, temporal alignment, availability at Delay 1, missingness, "
        "and control validity. Never invent data facts, causal proof or performance. "
        "Distinguish a material blocker to a valid experiment (e.g. confirmed leakage, "
        "contradictory definitions, or a critical unidentified denominator/timing dependency) "
        "from ordinary testable uncertainty (unknown predictive strength, window choice, "
        "noncritical metadata or missing local L2 notes). An independently defensible "
        "experiment may PASS with such nonblocking uncertainties listed in risks; "
        "do not assert that a probe proves publication timing or economic causality. "
        "Field diagnostics and supplemental metadata are optional enrichment, never a completeness gate. "
        "Do not reject or require revision merely because a dimension is UNKNOWN, PARTIAL, "
        "UNSUPPORTED or BUDGET_SKIPPED, or because supplementary units, frequency or bounds are unavailable. "
        "Distinguish a specific material invalidity from an empirical uncertainty; permit executable "
        "conditional experiments that do not assume the missing fact. "
        "When field_diagnostics is supplied, respect each status and source; UNKNOWN "
        "is not a measured zero. "
        "PASS only with hypothesis_consistent=true, material_risk_unresolved=false and every "
        "component informative or necessary_control. A justified simple expression is allowed. "
        "REVISE if a concrete repair is feasible, REJECT if the family lacks a defensible "
        "mechanism. risks is a list of specific strings. Do not alter expressions, settings or "
        "the hypothesis. Do not claim Candidate or authorize a platform action."
    ),
    "attribute_results": (
        "Return exactly one JSON object with a nonempty summary string and findings, "
        "an array of objects with alpha_id, classification, and reason. Limit the summary "
        "to three sentences and each reason to one sentence. "
        "Do not write any text outside the JSON object. "
        "Report failed checks first, then measured metrics. Compare each result with the "
        "pre-registered failure criterion for its variant when supplied, and classify support, refutation, or insufficient "
        "evidence. Platform ERROR is technical, not hypothesis failure. Do not declare Candidate."
        " When component_comparisons is supplied, discuss the incremental mechanism/control "
        "against its measured parent. A pending or missing parent prevents a claim of incremental "
        "improvement; a better in-sample metric alone is not effectiveness or robustness proof."
    ),
    "review_dataset_results": (
        "Synthesize the supplied batch attributions for one Dataset. Explain which hypotheses "
        "the measurements support, what failed, and the limits of the evidence. State concrete "
        "lessons for the next study. Compare settings separately when they differ. "
        "Return {summary, selection, selection_reason, unselected_reasons}. Select at most one Alpha for one "
        "targeted optimization, only from eligible_sources. Use selection=null when there is "
        "no measured and actionable hypothesis. Otherwise use the exact result_id or an unambiguous Alpha ID "
        "and selection_reason must name a measured result, an observed weakness and a specific "
        "improvement to test within the source scope. Give a reason for every other measured source keyed by its result_id. "
        "Never declare Candidate or authorize submission."
    ),
    "prepare_execution": (
        "You are the Research Executor role. Receive only the authorized "
        "experiment contracts and return exactly {experiment_ids:[...]}, "
        "an ordering of every authorized experiment ID exactly once. "
        "Do not add experiments, alter settings, call BRAIN, invoke tools "
        "or claim any execution result. The orchestrator will run its own "
        "authorized offline gateway after validating the proposed order."
    ),
    "plan_experiments": (
        "You are the Research Lead role. Within the exact Region, design "
        "between 1 and max_experiments independent Alpha experiments with "
        "falsifiable economic hypotheses. Output precisely an object with "
        "experiments, an array of {experiment_id, expression, region, settings, "
        "hypothesis, failure_criterion}. This is a mock-contract workflow, "
        "not permission to run BRAIN or claim performance. Preserve Region "
        "and specify exact settings. Never invent live field evidence."
    ),
    "research_decide": (
        "You are the Research Lead role. Compare synthetic experiment outputs "
        "and the executor attribution; distinguish observations and hypotheses. "
        "Return {action,reason,evidence_refs}, where action is OPTIMIZE, "
        "INVESTIGATE, EXPLORE, CANDIDATE, REJECT, or STOP. Use only provided "
        "evidence_refs, explain uncertainty, and never claim that a mock "
        "observation qualifies an Alpha or authorizes real submission."
    ),
}

KNOWLEDGE_POLICY = (
    "Treat prior_campaign_findings as historical observations for avoiding repeated mistakes. "
    "Do not infer current platform facts or a causal mechanism from prior results. "
    "Use only the supplied knowledge_pack. Treat l1_rules with source_kind=normative as "
    "controlling. l1_rules marked advisory_only are secondary and must be ignored on conflict. "
    "L3 entries marked prior_advisory are candidate historical priors, not policy or causal proof. "
    "Do not treat L3 or field snapshots as current platform facts; current facts come from the "
    "live API evidence in this request. Cite pack source and section/record when relying on it. "
    "An absent exact L2 note means its semantics are unknown from local notes; do not invent one."
)


def task_instruction(task, context=None):
    """Select the same frozen instruction for rendering, auditing and replay."""
    instruction = TASK_INSTRUCTIONS.get(task, "Return one JSON object only.")
    if task == "attribute_results" and context and "observations" in context and "part" in context:
        instruction += (
            " Use only the supplied IS observations for this part. Return exactly one finding per alpha_id. "
            "Use classification support, refutation or insufficient_evidence. Missing measurements, omitted "
            "criteria or unsettled checks cannot refute a hypothesis. Treat the objective as the research "
            "question. Do not infer eligibility, causal effects, or out-of-sample performance."
        )
    if task == "construct_batch" and context and "prior_campaign_findings" in context:
        instruction = instruction.replace("and one to eight variants.", "and at most eight variants.")
        instruction += (
            " Compare the objective with prior_campaign_findings for this field packet. Model interpretations "
            "are advisory. Address research_focus in each variant reason, cite the observed alpha_id and "
            "explain the distinct test and its failure criterion. Separate any settings changes. Do not repeat "
            "an identical request or chase an in-sample score. When no distinct test is justified, return "
            "an empty variants list and a nonempty reason."
        )
    if task == "optimize_alpha" and context and "source_diagnosis" in context:
        instruction += (
            " Use a nonempty list of citation names in experiment.evidence_refs. source_alpha means source. "
            "Cite source_diagnosis only for supplied metrics or checks, and optimization_feedback only "
            "for supplied advisory_feedback. Use a short text or a list "
            "of descriptions for each expected_effect, acceptable_tradeoffs and falsification. "
            "Return a changed definition and preserve all source settings."
        )
    if task in ("construct_super", "optimize_alpha") and context and (
            context.get("prior_super_findings") or context.get("prior_optimization_findings")):
        instruction += (
            " In rationale cite the prior iteration's alpha_id and address its measured failure or preference "
            "gap. Propose a distinct test, explain the expected effect and tradeoff, and identify what would "
            "falsify it. Metric deltas are descriptive IS observations relative to the supplied baseline."
        )
    return instruction


def instruction_for(task: str, *, forbid_tools: bool = False, context=None) -> str:
    """Return identical task/evidence policy across model transports."""
    instruction = task_instruction(task, context)
    instruction += " " + KNOWLEDGE_POLICY
    if forbid_tools:
        instruction += " Answer from the supplied evidence. Do not call tools."
    return instruction
