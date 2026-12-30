"""Canonical research decision prompts, independent of backend transport."""

from alpha_research.domain.field_probe_policy import FIELD_EVIDENCE_KEYS
from alpha_research.domain.profile_semantic_schema import AXES, TASKS
from alpha_research.domain.signal_variants import MAX_REVIEW_VARIANTS, STANDALONE_POLICY
from alpha_research.integrations.model.errors import ModelError


_PLAN_RULE = (
    "A standalone hypothesis can support several structurally distinct signals. "
    "Keep them under ONE hypothesis with one anchor and the same mechanism, direction, "
    "horizon and falsification criterion. A comparison needs baseline, mechanism "
)
_IMPLEMENTATION_RULE = (
    "For design=standalone prefer 2 or 3 structurally distinct implementations when justified. "
    f"Return one if only one is defensible, never more than {MAX_REVIEW_VARIANTS}. "
    "Each must use ALL declared fields and preserve the hypothesis, direction, horizon and "
    "failure criterion. For each reason explain what distinct information the structure extracts "
    "or which specific risk it controls relative to the other implementations. Consider different "
    "extraction, risk normalization, robustness to outliers or conditional activation only where "
    "the supplied evidence supports them. Never fill a quota. Changing windows, thresholds, "
    "coefficients, signs, optional arguments, equivalent arithmetic or redundant nesting alone "
    "does not count. Each implementation must stand on its own and pass independent review. "
)

# Keep the precise historical sentences only for requests frozen before the
# variant policy. The rest of the instruction and its route binding are shared.
_SINGLE_SIGNAL_RULES = {
    "plan_dataset_structures": (_PLAN_RULE,
        "A standalone hypothesis needs one justified signal; comparison needs baseline, mechanism "),
    "construct_field_expressions": (_IMPLEMENTATION_RULE,
        "For design=standalone return exactly one signal using all declared fields. "),
}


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
    "discover_dataset_semantics_v1": (
        "Analyze only the frozen native Dataset definition and its bounded field sample. Return exactly "
        "{claims, limitations}. Each claim has {axis, statement, limitations}; axes are economic_domain, "
        "economic_object, data_source, generation_mechanism, information_type, temporal_characteristics, "
        "indicator_system, research_boundary, quality_risks, research_opportunities. At most one claim per axis. "
        "State that interpretations are inferred from supplied definitions, not measured member properties. "
        "Leave claims empty when the Dataset description and field evidence cannot support them. "
        "Do not invent fields, values, update timing, predictive results or platform properties. No tools or simulations."
    ),
    "discover_research_patterns_v1": (
        "Using only the supplied frozen Dataset field sample and proposed research directions, return exactly "
        "{methods, patterns, limitations}. Each method has {id, name, purpose, preconditions, limitations}. "
        "Each pattern has {id, name, direction_id, field_ids, construction, expected_behavior, falsification, "
        "limitations}. Use only supplied direction and field IDs; at most 8 distinct fields per pattern. "
        "Describe conceptual methods and signal construction, not an executable expression or an approved "
        "operator. State uncertainty and a testable failure criterion. Do not claim observed performance, "
        "causality, platform validity or Candidate status. No tools or simulations."
    ),
    "discover_field_semantics_v1": (
        "Review only the supplied verified field definition. Return exactly {claims, limitations}. "
        "Each claim has {axis, statement, limitations}; axes are economic_domain, generation_mechanism, "
        "information_characteristics, time_basis, unit_basis, quality_risks, research_opportunities. "
        "Use at most one claim per axis. Treat descriptions as source facts and economic interpretations as "
        "uncertain hypotheses. Leave claims empty when the definition does not support an interpretation. "
        "Do not assert observed distribution, release timing, causality, predictiveness or Alpha performance. "
        "Do not invent fields, request tools or simulations."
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
    "discover_data_taxonomy": (
        "Analyze the supplied verified directory member sample. Propose economic semantic "
        "classification axes, reusable deterministic rules and field families where appropriate. "
        "Never invent fields or claim measured relationships. The sample may not be exhaustive. "
        "Return exactly {rules, exclusive_axes, rationale, limitations}. Rules are objects "
        "{id, axis, label, attribute, matcher, value}; attribute is id/name/description/type/units; "
        "matcher is exact/token/prefix/suffix. Use only patterns with a supporting sample match. "
        "Use the field_family axis only for justified logical groups of fields, not platform categories. "
        "Do not include provenance fields: the application binds actual recorded call evidence. "
        "Leave uncertain members unclassified. No expression generation, model tools or simulation."
    ),
    "discover_research_directions": (
        "Independently propose research directions from supplied platform field descriptions. "
        "Data taxonomy or prior profiles are optional; no assumption of measured signal efficacy. "
        "Return exactly {directions, limitations}; each direction has id, name, mechanism, hypothesis, "
        "falsification, field_roles, methods. Each field_role has role, information_type, candidate_fields. "
        "Candidate fields must be in the supplied sample; methods are conceptual, not validated operators. "
        "Distinguish different economic mechanisms rather than cosmetic expression variations. "
        "Do not claim prediction performance or execution eligibility; do not request simulations."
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
    "select_dataset": (
        "Choose one dataset_id from the supplied live eligible Dataset pool. Explain its economic "
        "relevance and available evidence; do not invent field evidence. Preserve the supplied "
        "Region, Category, Delay, Universe, and objective. "
        "Return {dataset_id, reason}."
    ),
    "plan_probes": (
        "Screen fields using the supplied platform catalog: field description, type, coverage, "
        "dateCoverage, alphaCount, userCount, and valueScore when present. "
        "Popularity and scores are screening signals, not proof of performance. "
        "For routine screening, incomplete semantic detail or missing L2 notes alone "
        "should not exclude an otherwise eligible field. "
        "For probe measures use only these exact dimension IDs: "
        + ", ".join(FIELD_EVIDENCE_KEYS) + ". "
        "Generic diagnostic simulations only provide approximate nominal coverage and, with a "
        "nonzero-value test, usable observations. Do not claim other evidence from these probes. "
        "Do not use field-to-field division or subtraction, including a field divided by itself. "
        "Use only operators in context.operators when supplied. If validation_feedback is present, "
        "correct the rejected probe in previous_probe_plan and return a complete revised plan. "
        "Return core_fields as a nonempty list of unique exact field IDs from context.fields. "
        "The mandatory field-evidence dimensions are owned by deterministic system policy; "
        "do not output required_dimensions or requirement_reason. The system derives the "
        "required dimensions for every selected core field. Use the platform's coverage as evidence. Return no probes "
        "for routine field screening. If screening_only is true, always return probes: []. "
        "If diagnostic_simulations_allowed is false, always return probes: [] because "
        "this execution has no diagnostic Simulation budget. Otherwise propose a probe only "
        "when the research objective calls for a specific diagnostic question that the supplied "
        "catalog cannot answer. Each probe "
        "needs field_id (one of core_fields), expression, question, measures, "
        "economic_relevance, expected, failure_criterion, "
        "and a research object with nonempty idea, data_rationale, operator_rationale, "
        "field_relationship, settings_rationale, expected_behavior, failure_criterion. "
        "Diagnostic Sharpe is never Alpha performance. "
        "Return {core_fields, probes, reason}; "
        "use an empty probes list when no diagnostic simulation is needed."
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
    "analyze_dataset_semantics": (
        "Analyze the captured Dataset description in the context of the supplied field pool, "
        "not Alpha expressions. Return exactly {dataset:{description_excerpt,interpretation,"
        "uncertainties,attributes}}. Copy a nonempty verbatim description_excerpt from the "
        "Dataset description when available. If field_metadata_policy is optional_enrichment_v1 "
        "and the source description is absent, return description_excerpt:null and a specific uncertainty; "
        "do not fabricate an excerpt or block the packet. Interpretation is an inference, not a verified platform fact. "
        "attributes must have exactly the supplied attribute_keys. Each attribute is null "
        "when unsupported, or {value:string,source_excerpt:string} where the excerpt is a "
        "verbatim substring of the Dataset description. Never infer data vendor, publication "
        "lag or information source from identifier conventions. uncertainties is a list "
        "of nonempty specific questions. If validation_feedback is supplied, correct the "
        "rejected decision using the same captured sources and full requested schema. "
        "Keep the result compact."
    ),
    "analyze_field_semantics": (
        "Analyze only the supplied field packet using the prior Dataset analysis. "
        "Return exactly {fields:[{field_id,description_excerpt,semantic_role,interpretation,"
        "uncertainties,signal_use,attributes}]} in the original packet order, exactly once "
        "per field. Use verbatim description excerpts where present, no invented source facts. "
        "Under optional_enrichment_v1, use description_excerpt:null and specific uncertainties "
        "for absent descriptions. Unknown units, timing, distribution, and diagnostics do not disqualify a field. "
        "semantic_role is level/change/expectation/realized/surprise/dispersion/frequency/"
        "breadth/risk/metadata/other/unknown; signal_use is signal/auxiliary/metadata/unknown. "
        "These classifications are hypotheses, not proof of predictiveness. attributes "
        "contains exactly the supplied attribute_keys. Each value is null (Unknown) or "
        "{value:string,source_excerpt:string} grounded in the exact field description. "
        "For unit, update_frequency and publication_lag you may instead copy the exact "
        "supplied units, updateFrequency or publicationLag as {value,source_key}. "
        "Do not infer units, forecast horizon or timing from identifiers alone. "
        "Return a list of specific uncertainties. If validation_feedback is supplied, "
        "return the entire corrected original field packet; never fill unsupported "
        "attributes with guesses. Copy source substrings exactly. No expressions or return forecasts."
    ),
    "build_field_relationship_graph": (
        "Build a sparse economic relationship graph from the supplied frozen semantic profile "
        "of the fixed field pool, not from identifier similarity or performance speculation. "
        "Return {edges:[{from_field,to_field,relationship_type,economic_relation,unit_alignment,"
        "time_alignment,source_excerpts,uncertainties}],unresolved:[reason]}. Use at most max_edges "
        "and only supplied relationship_types and alignment_values. Distinct endpoints must be "
        "actual field IDs. source_excerpts maps the two exact IDs to their exact description_excerpt "
        "from the profile (null where the source is absent; null is not positive evidence). "
        "Explain the economic relation and both alignments; unknown is allowed "
        "with a specific uncertainty. Never claim measured correlation or proven comparability. "
        "Do not create edges just to connect fields. List coverage limitations and material "
        "unresolved relations even when edges is empty. Do not construct expressions."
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
    "plan_dataset_structures": (
        "Analyze the ENTIRE supplied fixed Dataset field pool before proposing expressions. "
        "Select only economically justified predictive hypotheses, "
        "not a quota of fields. Explain why information available at Delay 1 may predict future "
        "relative returns, the direction, horizon, units, timing and falsification. A single field "
        "can be a real signal (revision, surprise, acceleration, persistence, reversal); multiple "
        "fields can express relative value, term structure, uncertainty or conditional mechanisms. "
        "Currency codes, dates, IDs and record availability alone are not production signals unless "
        "there is a specific predictive mechanism grounded in supplied evidence. Do not manufacture "
        "one just to cover a field. Do not use missing optional diagnostics, metadata or descriptions "
        "alone as an unresolved reason: formulate a conditional and falsifiable research hypothesis "
        "from the available evidence where possible, without claiming a known economic direction or timing. "
        "Prefer an independent single-field experiment when cross-field alignment is not established. "
        "Return the relationships and unresolved schema below, but allow "
        "one or more distinct fields per hypothesis; additionally each row MUST contain design "
        "(standalone or comparison), expected_sign (positive, negative or conditional), "
        "prediction_horizon and evidence_basis (specific supplied field/operator evidence). "
        "If mechanism_memory_contract is supplied, each hypothesis must declare evaluation_rule "
        "(null when not scientifically justified, otherwise {metric,basis,direction,support_threshold,"
        "falsify_threshold,min_years}). metric is sharpe, returns, turnover or pnl, measured per year. "
        "basis is absolute for standalone or delta_vs_baseline for comparison; direction is higher "
        "or lower. Thresholds must be finite, distinct and ordered consistently; min_years is an "
        "integer at least 2. Set a rule only when the threshold has economic or research justification; "
        "do not invent numeric thresholds to force a verdict. All measured aligned annual windows "
        "must meet a declared threshold to support or falsify that specific experiment. "
        "Use mechanism_history as prior experimental observations, not universal truth; avoid "
        "repeating uninformative experiments without a specific changed hypothesis or control. "
        "If a relationship_graph is supplied, every hypothesis must return graph_edge_ids: "
        "cite a connected set of actual graph edges covering all used fields, or [] for a "
        "single-field hypothesis. Include field_usage for every used field. Do not echo or modify "
        "the frozen semantic_profile or graph. "
        "When research_type is PPA, every hypothesis must fit ppa_expression_limits: no more "
        "than three distinct fields and an implementable eight-operator signal. Do not treat "
        "complexity limits as a target, and do not change the PPA profile. "
        f"{_PLAN_RULE}"
        "and structural control. Keep a unique anchor per family; do not enumerate windows or "
        "duplicate mechanisms. An empty relationships list with meaningful unresolved reasons is valid. "
        "All permitted live operators may be considered if the mechanism justifies their use; "
        "no arbitrary minimum operator count, and no unsupported field semantics. "
        "Map economically meaningful relationships: comparable differences/ratios, term structures, "
        "relative surprises, and residual information. Use only supplied field/operator evidence; "
        "do not infer units, timing, element alignment, or a return direction from field names alone. "
        "Return {relationships:[{id,anchor_field,field_ids,mechanism,unit_alignment,time_alignment,"
        "normalization,denominator_risk,expected_behavior,failure_criterion,control_question}],unresolved:[reason]}. "
        "Include the additional hypothesis attributes specified above. All text values must be "
        "substantive strings. Each hypothesis uses one or more distinct screened fields from this Dataset, "
        "with a unique id and anchor_field drawn from its field_ids. Record uncertainties and "
        "unsupported mechanisms in unresolved. "
        "Raw or transformed field differences and ratios require comparable units/timing or an explicit "
        "normalization, denominator risks, a falsifiable mechanism and an ex-ante failure criterion. "
        "Arithmetic or conditional operators need an explicit economic purpose and live catalog support. "
        "Ordinary Regular has no operator-count target; meaningful relationships matter more than length. "
        "This is a research plan, not evidence of performance or Candidate qualification."
        " Use prior component comparisons to retain or remove components based on measured gains, "
        "failed gates, turnover, period stability and correlation evidence. Do not chase the largest "
        "in-sample Sharpe or treat missing controls or unverified out-of-sample performance as success."
    ),
    "construct_field_expressions": (
        "Implement ONLY the supplied signal_hypotheses "
        "for target_field_ids, using their exact fields, economic mechanism, prediction horizon "
        "and expected direction. The Dataset-wide plan is already frozen; the relevant field "
        "descriptions and operator catalog are supplied. Return the fields/variants/research schema "
        f"below. {_IMPLEMENTATION_RULE}"
        "For design=comparison return EXACTLY THREE variants IN ORDER: a justified single-anchor "
        "baseline, the mechanism using every declared field, and a structural control using the "
        "same fields. Single-field comparisons are allowed. Each additional component must add "
        "testable information or isolate a risk, not merely another rank, window or sign. "
        "Use information extraction, meaningful transformations, conditional execution or "
        "normalization when economically justified; do not pad expression length. Explain each "
        "component in reason and the seven research strings. For a justified conditional or "
        "arithmetic structure, explain its incremental role, scaling and failure condition. "
        "No arbitrary banned operators beyond live catalog, exact hypothesis binding and PPA rules. "
        "Missing supplementary information is not a reason to return an empty family. Use a "
        "valid transformation that does not rely on the unknown attribute; describe uncertainty "
        "and test the hypothesis empirically. Do not generate coverage-only baselines or other fields. "
        "If the hypothesis cannot be "
        "implemented faithfully, return an empty variants list with unresolved_reason; the entire "
        "family will be rejected rather than falling back to rank. If validation_feedback is "
        "present, repair the full rejected family once. Treat observed_simulation_feedback only "
        "as verified in-sample observations, not causality, approval or out-of-sample performance; "
        "use it to avoid repeating ineffective implementations when compatible with the frozen hypothesis. "
        "For each field in vector_field_ids, first choose a compatible operator from "
        "vector_adapters using its catalog description. In every expression, apply a "
        "supplied vec_* operator directly to each VECTOR field before any time-series or "
        "cross-sectional processing. Explain what the chosen aggregation measures in "
        "operator_rationale. If paired elements cannot be aligned, reject the unsupported family "
        "rather than substituting a coverage-only baseline. "
        "Return {\"fields\":[{\"field_id\": ..., \"variants\":[{\"expression\": ..., "
        "\"reason\": ..., \"research\": {...}}]}]}. Use distinct executable FASTEXPR variants "
        "with exactly the declared hypothesis fields and preserve the supplied settings. "
        "Each research object requires idea, data_rationale, operator_rationale, "
        "field_relationship, settings_rationale, expected_behavior, and failure_criterion "
        "as substantive strings. Keep each rationale specific and concise, normally one or two "
        "sentences. Do not repeat the entire fixed settings tuple, policy citations, field catalog, "
        "or operator definitions inside every variant. Explain only the relevant mechanism, "
        "uncertainty and falsification. Return exactly one complete JSON object, no commentary, "
        "continuation or extra blocks. Prefer distinct hypotheses or justified controls over parameter grids. "
        "Do not repeat prior expressions. Read the complete fields pool through the frozen plan "
        "and construct only the supplied hypotheses. A structural control must change the operator "
        "structure, not merely its window, constant or sign. Repair the entire rejected family in "
        "the original order; if it cannot be implemented, explain unresolved_reason. "
        "Apply 8-operator/3-field limits only to an explicit PPA research_type."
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
    "model_probe": (
        "Connectivity contract only: return exactly one JSON object with keys "
        "ready and contract: {ready:true,contract:'model_probe_v1'}. "
        "Do not call tools, browse, alter files, or assume BRAIN is available. "
        "Do not include any other keys or prose."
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
    "diagnose_failures": (
        "Explain the deterministic signatures without changing the gate verdict. Choose only "
        "among remedies listed for each Alpha. If no verified remedy is listed, recommend "
        "no_known_remedy, abandon, or mechanism_review; never invent an action or remedy_id. "
        "Return {alphas: {alpha_id: {recommendation, remedy_id, rationale, evidence_refs}}}. "
        "recommendation is no_known_remedy, abandon, mechanism_review, or use_remedy. "
        "use_remedy is allowed only when remedy_id exactly matches a verified candidate."
        " The diagnosis is a distilled evidence report: performance, correlation and robustness are "
        "overlapping categories; pending or unclassified evidence is not a measured signal failure. "
        "Keep observed metrics separate from possible causes, counterevidence and missing measurements. "
        "Low Fitness or high turnover alone does not prove costs or overfitting; sub-universe is not a "
        "time-stability test. No top-ten concentration or long/short PnL may be inferred from counts/settings. "
        "Use mechanism_review to request a falsifiable investigation when no verified remedy applies."
    ),
    "review_candidate": (
        "Review the verified preregistration, live checks, correlations and result for "
        "unresolved robustness or trade-offs. Return {verdict, reason, evidence_refs}; "
        "verdict must be CLEAR, ROBUSTNESS_REVIEW, or TRADEOFF_REVIEW. Do not mark CLEAR "
        "when evidence is missing or a warning is unresolved. Never authorize submission."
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
    "decide_next": (
        "Use the attributed result and prior case batches to choose a new independently "
        "justified research direction or pause. Return {action, reason}; action is "
        "continue or pause. Do not repeat expressions, relabel an old branch to reset "
        "its budget, or switch a user-fixed Dataset. A weak batch alone is not economic "
        "exhaustion. Leave unresolved reviews pending and continue only valid work."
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
    if task in _SINGLE_SIGNAL_RULES and context is not None:
        if "standalone_policy" not in context:
            current, previous = _SINGLE_SIGNAL_RULES[task]
            return instruction.replace(current, previous, 1)
        if context["standalone_policy"] != STANDALONE_POLICY:
            raise ModelError("unknown standalone signal policy")
    return instruction


def instruction_for(task: str, *, forbid_tools: bool = False, context=None) -> str:
    """Return identical task/evidence policy across model transports."""
    instruction = task_instruction(task, context)
    instruction += " " + KNOWLEDGE_POLICY
    if forbid_tools:
        instruction += " Answer from the supplied evidence. Do not call tools."
    return instruction
