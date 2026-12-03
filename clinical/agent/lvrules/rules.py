"""Deterministic rules for the stewardship, IV to PO, ADE monitoring and opioid stewardship modules (ADR 0017: rules decide, the model only explains).

Each rule reads a Snapshot and the knowledge base and returns findings. A finding carries the data it rests on
(evidence) and the references in clinical/scenarios/citations.json it cites, so the explanation step can only restate
what the rule saw. A rule that lacks the data it needs stays silent rather than guessing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .knowledge import Knowledge
from .snapshot import Culture, Prescription, Snapshot


@dataclass(frozen=True)
class Finding:
    rule: str
    module: str
    type: str
    drug: str
    summary: str
    evidence: tuple[str, ...] = ()
    refs: tuple[str, ...] = field(default=())

    def key(self) -> tuple[str, str, str]:
        return (self.module, self.type, self.drug)


def _finding(kb: Knowledge, rule: str, type_: str, agent: str | None, summary: str, evidence: list[str],
             extra_refs: tuple[str, ...] = (), variant: str = "", refs: tuple[str, ...] | None = None,
             drug: str | None = None) -> Finding:
    """refs, when given, replaces the rule's references (a subset of them, for a criterion only some support). drug
    names the finding when no drug is involved (untreated bacteriuria names the organism)."""
    spec = kb.rules[rule]
    assert refs is None or set(refs) <= set(spec["refs"]), (rule, refs)
    # A reviewed reason the model restates instead of writing its own (owner decision, 2026-11-12).
    why = kb.why.get(f"{rule}/{variant}" if variant else rule)
    if why:
        evidence = evidence + [f"Why it matters: {why['text']}"]
    return Finding(rule, spec["module"], type_, drug or kb.display(agent), summary, tuple(evidence),
                   (tuple(spec["refs"]) if refs is None else refs) + extra_refs)


def _recent_fever(s: Snapshot, kb: Knowledge) -> bool:
    """A temperature at or above the fever threshold within the afebrile window before the newest charted time."""
    window = s.as_of - timedelta(hours=kb.thresholds["afebrile_hours"])
    return any(v.temperature_f is not None and v.temperature_f >= kb.thresholds["fever_f"]
               for v in s.vitals if v.taken >= window)


def bug_drug_mismatch(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """An active antimicrobial tested resistant against a final isolate."""
    out = []
    for p in s.active_antimicrobials():
        for c in s.final_isolates():
            hit = [x for x in c.susceptibilities if x.agent == p.agent and x.interpretation == "R"]
            if hit:
                out.append(_finding(kb, "bug-drug-mismatch", "bug-drug-mismatch", p.agent,
                                    f"{c.organism} ({c.specimen or 'specimen'}) is resistant to "
                                    f"{kb.display(p.agent).lower()}, which the patient is receiving.",
                                    [f"{c.specimen} culture collected {c.collected:%Y-%m-%d %H:%M}: {c.organism}",
                                     f"{kb.display(p.agent)}: R", f"Active: {p.text}, started {p.start}"]))
                break
    return out


def ampc_third_generation_cephalosporin(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """A third-generation cephalosporin for an organism at moderate risk of inducible AmpC, at any site.

    IDSA 2026 (Question 2.4) suggests generally avoiding third-generation cephalosporins for these organisms even when
    susceptible, and does not suggest them for invasive infections; completing an empirically started course may be
    reasonable in a non-severe infection with clinical improvement and source control. The guidance does not define
    non-severe, so the finding states the condition and leaves that judgment to the pharmacist (owner decision,
    2026-11-12). Bacteremia only until #212; since then also pyelonephritis or another complicated UTI, and cystitis
    (owner decision, 2026-11-21, from an OpenEvidence answer on the cystitis case), each with its own alternatives."""
    conditions = {name for problem in s.problems for name in kb.condition_of(problem.icd10)}
    upper_tract = next((n for n in conditions if kb.conditions[n].get("complicated_uti")), None)
    order = {"blood": 0, "urine": 1}
    isolates = sorted((c for c in s.final_isolates()
                       if c.specimen in order and kb.organism_in(c.organism_code, "inducible-ampc")),
                      key=lambda c: order[c.specimen])
    out = []
    for p in s.active_antimicrobials():
        if not kb.has(p.agent, "third_generation_cephalosporin") or not isolates:
            continue
        drug = kb.display(p.agent).lower()
        c = isolates[0]   # blood first: the bloodstream infection decides the advice
        kind = "Blood" if c.specimen == "blood" else "Urine"
        evidence = [f"{kind} culture collected {c.collected:%Y-%m-%d %H:%M}: {c.organism}",
                    f"Active: {p.text}, started {p.start}"]
        # Same fever threshold and window as the IV to PO rule; "yet": the exception can apply once the fever resolves
        # (owner decision, 2026-11-12).
        if _recent_fever(s, kb):
            exception = ("The exception for completing an empirically started course (non-severe infection, clinical "
                         "improvement, source control) does not apply yet: fever in the last 24 hours.")
            evidence.append(f"Temperature of {kb.thresholds['fever_f']} F or more in the last "
                            f"{kb.thresholds['afebrile_hours']} hours")
            variant = "febrile"
        else:
            exception = ("If it was started empirically, completing the course may be reasonable only if the infection "
                         "is non-severe, the patient is improving and the source is controlled.")
            variant = ""
        risk = (f"the organism has a moderate risk of inducible AmpC, so {drug} is generally avoided even when "
                "susceptible.")
        if c.specimen == "blood":
            summary = f"{c.organism} bacteremia on {drug}: {risk} {exception} Cefepime is the usual alternative."
        elif upper_tract:
            site = kb.display_condition(upper_tract)
            evidence.append(f"Problem list: {site}")
            summary = (f"{c.organism} {site} on {drug}: {risk} {exception} Cefepime, adjusted for renal function, is "
                       "the usual IV alternative; a susceptible oral agent is another when the patient is ready.")
        else:
            # IDSA 2026 (Question 2.7): nitrofurantoin or TMP-SMX preferred for AmpC cystitis; a single-dose
            # aminoglycoside among the alternatives. Which of the preferred agents this isolate allows comes from its
            # susceptibilities.
            tested = {x.agent: x.interpretation for x in c.susceptibilities}
            if "cystitis" in conditions:
                evidence.append("Problem list: cystitis")
            preferred = [a for a in ("nitrofurantoin", "trimethoprim-sulfamethoxazole") if tested.get(a) == "S"]
            if preferred:
                which = " and ".join(kb.display(a).lower() for a in preferred) + " test susceptible"
            elif all(a in tested for a in ("nitrofurantoin", "trimethoprim-sulfamethoxazole")):
                which = "neither is active on this isolate"
            else:
                which = "where susceptible"
            site = "cystitis" if "cystitis" in conditions else "urine (no upper tract source charted)"
            summary = (f"{c.organism} {site} on {drug}: {risk} "
                       f"{exception} For cystitis the preferred agents are nitrofurantoin or "
                       f"trimethoprim-sulfamethoxazole ({which}); alternatives include a single dose of an "
                       "aminoglycoside or cefepime, adjusted for renal function.")
        out.append(_finding(kb, "ampc-third-generation-cephalosporin", "suboptimal-agent", p.agent, summary,
                            evidence, variant=variant))
    return out


def mssa_vancomycin(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """Vancomycin for oxacillin-susceptible S. aureus bacteremia without an anti-staphylococcal beta-lactam."""
    active = s.active_antimicrobials()
    if any(kb.has(p.agent, "antistaphylococcal_beta_lactam") for p in active):
        return []
    vanco = [p for p in active if p.agent == "vancomycin"]
    for c in s.final_isolates():
        oxacillin_s = any(x.agent == "oxacillin" and x.interpretation == "S" for x in c.susceptibilities)
        if vanco and c.specimen == "blood" and kb.organism_in(c.organism_code, "staphylococcus-aureus") and oxacillin_s:
            return [_finding(kb, "mssa-vancomycin", "de-escalation", "vancomycin",
                             "Oxacillin-susceptible S. aureus bacteremia on vancomycin: an anti-staphylococcal "
                             "beta-lactam (cefazolin, nafcillin or oxacillin) is preferred.",
                             [f"Blood culture collected {c.collected:%Y-%m-%d %H:%M}: {c.organism}", "Oxacillin: S",
                              f"Active: {vanco[0].text}, started {vanco[0].start}"])]
    return []


def meningitis_listeria(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """Empiric therapy for bacterial meningitis without Listeria coverage, at or above the age threshold or with a
    Listeria risk factor on the problem list (knowledge listeria_risk_factors)."""
    if not any("bacterial-meningitis" in kb.condition_of(p.icd10) for p in s.problems):
        return []
    active = s.active_antimicrobials()
    age = s.age_on(s.as_of.date())
    risks = {}   # group -> the first chart problem in it
    for p in s.problems:
        for group in kb.listeria_risks(p.icd10):
            risks.setdefault(group, p)
    by_age = age >= kb.thresholds["listeria_age"]
    if not active or not (by_age or risks):
        return []
    if any(kb.has(p.agent, "covers_listeria") for p in active):
        return []
    groups = kb.listeria_risk_factors
    # IDSA 2004 gives ampicillin by age only (its Table 4 has no immunocompromised row); ESCMID 2016 adds the risk
    # factors. WHO 2025 sets its age risk at over 60 and lists most of the groups; it is cited as supporting evidence.
    criteria = []
    if by_age:
        criteria.append(f"age over {kb.thresholds['listeria_age']}, IDSA 2004 and ESCMID 2016")
    if risks:
        criteria.append("Listeria risk factor on the problem list (" + ", ".join(groups[g]["display"] for g in risks)
                        + "), ESCMID 2016")
    who_reasons = []
    if age > kb.thresholds["listeria_age_who"]:
        who_reasons.append(f"age over {kb.thresholds['listeria_age_who']}")
    who_reasons += [groups[g]["display"] for g in risks if groups[g]["who"]]
    refs = ("idsa-meningitis-2004",) if by_age else ()
    refs += ("escmid-meningitis-2016",)
    who = ("who-meningitis-2025",) if who_reasons else ()
    # The criterion is in the summary, not the data: given it as data, gemma4:26b wrote that the patient "does not
    # meet" it (2026-11-12), an inversion the guard cannot catch.
    return [_finding(kb, "meningitis-listeria", "missing-empiric-coverage", "ampicillin",
                     f"Empiric therapy for suspected bacterial meningitis at age {age} lacks Listeria coverage: "
                     "cephalosporins and vancomycin do not cover Listeria monocytogenes; add ampicillin. "
                     "(Criterion: " + "; ".join(criteria)
                     + (f"; WHO 2025, {', '.join(who_reasons)}, cited as supporting evidence." if who else ".") + ")",
                     [f"Age {age}", "Problem: suspected bacterial meningitis"]
                     + [f"Problem: {p.title}" for p in dict.fromkeys(risks.values())]
                     + ["Active: " + ", ".join(kb.display(p.agent) for p in active)], who, refs=refs)]


def double_anaerobic_coverage(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """An anaerobe-only agent alongside another agent that already covers anaerobes."""
    active = s.active_antimicrobials()
    out = []
    for p in active:
        if kb.has(p.agent, "anaerobic_only"):
            others = [q for q in active if q.agent != p.agent and kb.has(q.agent, "anaerobic")]
            if others:
                out.append(_finding(kb, "double-anaerobic-coverage", "redundant-coverage", p.agent,
                                    f"{kb.display(others[0].agent)} already covers anaerobes; "
                                    f"{kb.display(p.agent).lower()} duplicates that coverage.",
                                    [f"Active: {p.text}", f"Active: {others[0].text}"]))
    return out


def duration_review(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """An open-ended course past the review point for an indication with a recommended duration."""
    out = []
    for problem in s.problems:
        for name in kb.condition_of(problem.icd10):
            cond = kb.conditions[name]
            if "review_after_days" not in cond:
                continue
            courses = [p for p in s.prescriptions if p.agent and p.start >= s.encounter_start.date()]
            if not courses:
                continue
            start = min(p.start for p in courses)
            day = (s.as_of.date() - start).days + 1
            for p in s.active_antimicrobials():
                if p.end is None and day > cond["review_after_days"]:
                    guidance = cond.get("duration_text") or f"the recommended course is about {cond['recommended_days']} days"
                    out.append(_finding(kb, "duration-review", "duration-review", p.agent,
                                        f"Day {day} of antibiotics for {problem.title.lower()}; {guidance}; "
                                        f"{kb.display(p.agent).lower()} has no stop date.",
                                        [f"Day {day} of antibiotics, since {start}",
                                         *([f"Recommended course about {cond['recommended_days']} days"]
                                           if "recommended_days" in cond else []),
                                         f"Active without stop date: {p.text}"],
                                        tuple(cond.get("duration_refs", cond.get("refs", ())))))
    return out


def _stable(s: Snapshot, kb: Knowledge) -> tuple[bool, list[str]]:
    """Clinical stability at the newest vitals, and no fever within the afebrile window."""
    if not s.vitals:
        return False, []
    t = kb.thresholds["stability"]
    latest = max(s.vitals, key=lambda v: v.taken)
    checks = [
        latest.temperature_f is not None and latest.temperature_f <= t["max_temperature_f"],
        latest.pulse is not None and latest.pulse <= t["max_pulse"],
        latest.respiration is not None and latest.respiration <= t["max_respiration"],
        latest.oxygen_saturation is not None and latest.oxygen_saturation >= t["min_oxygen_saturation"],
        latest.systolic is not None and latest.systolic >= t["min_systolic"],
    ]
    recent_fever = _recent_fever(s, kb)
    def n(x):
        return "?" if x is None else f"{x:g}"
    evidence = [f"Vitals {latest.taken:%Y-%m-%d %H:%M}: T {n(latest.temperature_f)} F, HR {n(latest.pulse)}, "
                f"RR {n(latest.respiration)}, SpO2 {n(latest.oxygen_saturation)}%, SBP {n(latest.systolic)}",
                f"No temperature of {kb.thresholds['fever_f']} F or more in the last "
                f"{kb.thresholds['afebrile_hours']} hours"]
    return all(checks) and not recent_fever, evidence


def _oral_options(s: Snapshot, p: Prescription, kb: Knowledge, cuti: bool = False) -> list[str]:
    """Oral agents the data supports: the same drug when it is bioequivalent by mouth, otherwise an oral agent every
    final isolate tests susceptible to. With no final isolate and no bioequivalent form there is no option."""
    if kb.has(p.agent, "oral_bioequivalent"):
        return [f"{kb.display(p.agent).lower()} by mouth at the same dose"]
    isolates = s.final_isolates()
    if not isolates:
        return []
    per_isolate = []
    for c in isolates:
        options = set()
        for x in c.susceptibilities:
            test = kb.tests.get(x.loinc, {})
            if x.interpretation != "S" or "oral_step_down" not in test:
                continue
            if test.get("urinary_surrogate") and c.specimen != "urine":
                continue
            # CLSI's cefazolin surrogate predicts oral cephalosporins only in uncomplicated UTI (owner decision,
            # 2026-11-12); no condition in the knowledge base is an uncomplicated UTI yet, so it is not offered.
            if test.get("uncomplicated_uti_only"):
                continue
            # IDSA 2025 cUTI: after improvement on ceftriaxone, an oral third-generation cephalosporin is a reasonable
            # switch; IDSA 2026: not for moderate-risk AmpC organisms, where oral transition is TMP-SMX or a quinolone.
            if test.get("complicated_uti_after_ceftriaxone") and not (
                    cuti and p.agent == "ceftriaxone" and not kb.organism_in(c.organism_code, "inducible-ampc")):
                continue
            options.add(test["oral_step_down"])
        per_isolate.append(options)
    return sorted(set.intersection(*per_isolate))


def iv_to_po_switch(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """An IV antimicrobial in a clinically stable patient with an oral option the data supports.

    Oral intake is not charted in a structured form (owner decision, 2026-11-09): the finding asks the pharmacist to
    confirm it. Not offered for meningitis or S. aureus bacteremia."""
    if any("bacterial-meningitis" in kb.condition_of(p.icd10) for p in s.problems):
        return []
    if any(c.specimen == "blood" and kb.organism_in(c.organism_code, "staphylococcus-aureus")
           for c in s.final_isolates()):
        return []
    stable, evidence = _stable(s, kb)
    if not stable:
        return []
    # The guideline for each charted condition the knowledge base knows, after the stewardship guideline.
    condition_refs = tuple(dict.fromkeys(ref for problem in s.problems for name in kb.condition_of(problem.icd10)
                                         for ref in kb.conditions[name].get("refs", ())))
    conditions = {name for problem in s.problems for name in kb.condition_of(problem.icd10)}
    cautions = {t["oral_step_down"]: t["cuti_caution"] for t in kb.tests.values() if t.get("cuti_caution")}
    cuti = any(kb.conditions[n].get("complicated_uti") for n in conditions)
    out = []
    for p in s.active_antimicrobials():
        if p.route != "IV":
            continue
        options = _oral_options(s, p, kb, cuti)
        if not options:
            continue
        drug = kb.display(p.agent).lower()
        notes, refs = [], condition_refs
        # Since #212 the AmpC concern is its own finding (ampc_third_generation_cephalosporin) at every site, so this
        # finding no longer repeats it.
        if cuti:
            # IDSA 2025 cUTI (owner decision, 2026-11-12): caution for amoxicillin and similar oral beta-lactams only;
            # an oral third-generation cephalosporin after improvement on ceftriaxone is a reasonable switch.
            notes += [cautions[o] for o in options if o in cautions]
        out.append(_finding(kb, "iv-to-po-switch", "iv-to-po-switch", p.agent,
                            " ".join([f"Clinically stable on IV {drug}; oral options the data supports: "
                                      f"{'; '.join(options)}.", *notes,
                                      "Confirm the patient is taking food and drink by mouth before switching."]),
                            evidence + [f"Active: {p.text}, started {p.start}"], refs))
    return out


def duplicate_anticoagulation(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """Two different systemic anticoagulants active on the same day (ADE). The finding names the one started last,
    the order to question, and on the same start date the parenteral one (an inpatient order added to an oral
    anticoagulant is the usual duplicate); a heparin lock flush is not a systemic anticoagulant. Switching without overlap (the
    first stopped before or on the day the second starts) is not a finding."""
    active = [p for p in s.active_ade() if kb.systemic_anticoagulant(p.ade_agent)]
    if len({p.ade_agent for p in active}) < 2:
        return []
    active.sort(key=lambda p: (p.start, p.route != "PO", p.text))
    latest = active[-1]
    others = [p for p in active if p.ade_agent != latest.ade_agent]
    names = " and ".join(sorted({kb.display(p.ade_agent).lower() for p in others}))
    return [_finding(kb, "duplicate-anticoagulation", "duplicate-anticoagulation", latest.ade_agent,
                     f"{kb.display(latest.ade_agent)} was started while {names} is active: two systemic "
                     f"anticoagulants at once. Confirm whether both are intended; if one replaces the other, stop the "
                     f"first and start the second at the time of its next dose.",
                     [f"Active: {p.text}, started {p.start}" for p in active],
                     refs=tuple(dict.fromkeys(l for p in active if (l := kb.ade_label(p.ade_agent)))) or None)]


def opioid_cns_depressant(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """An active opioid order with an active benzodiazepine or gabapentinoid order (opioid stewardship, #198). One
    finding per sedative, named after it: in opioid stewardship it is the drug to question."""
    active = s.active_ade()
    opioids = sorted({kb.display(p.ade_agent).lower() for p in active if kb.drug_class(p.ade_agent) == "opioid"})
    if not opioids:
        return []
    out = []
    for p in sorted(active, key=lambda p: p.ade_agent or ""):
        cls = kb.drug_class(p.ade_agent)
        if cls not in ("benzodiazepine", "gabapentinoid") or any(f.drug == kb.display(p.ade_agent) for f in out):
            continue
        with_ = " and ".join(opioids)
        if cls == "benzodiazepine":
            summary = (f"{kb.display(p.ade_agent)} is active with {with_}: an opioid with a benzodiazepine. Confirm both "
                       f"are needed; if so, use the lowest effective doses and watch for sedation and respiratory depression.")
            refs = ("fda-oxycodone-label", "fda-lorazepam-label")
        else:
            summary = (f"{kb.display(p.ade_agent)} is active with {with_}: an opioid with a gabapentinoid. Watch for "
                       f"sedation and respiratory depression, and start the gabapentinoid at a low dose.")
            refs = ("fda-oxycodone-label", "fda-gabapentin-label", "fda-pregabalin-label")
        evidence = [f"Active: {q.text}, started {q.start}" for q in active
                    if q is p or kb.drug_class(q.ade_agent) == "opioid"]
        out.append(_finding(kb, "opioid-cns-depressant", f"opioid-{cls}", p.ade_agent, summary, evidence,
                            variant=cls, refs=refs))
    return out


def missing_bowel_regimen(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """An active opioid order with no stimulant or osmotic laxative order (opioid stewardship O3, #201). A stool softener
    alone does not count; a problem of diarrhea keeps the rule silent (SHM 2018, statement 10). Names the opioid
    started first."""
    active = s.active_ade()
    opioids = sorted((p for p in active if kb.drug_class(p.ade_agent) == "opioid"), key=lambda p: (p.start, p.text))
    if not opioids or any(kb.has_ade_condition(x.icd10, "diarrhea") for x in s.problems):
        return []
    if any(kb.drug_class(p.ade_agent) in ("stimulant-laxative", "osmotic-laxative") for p in active):
        return []
    names = " and ".join(sorted({kb.display(p.ade_agent).lower() for p in opioids}))
    softeners = [p for p in active if kb.drug_class(p.ade_agent) == "stool-softener"]
    summary = (f"No stimulant or osmotic laxative is ordered with {names}."
               + (" Docusate alone, a stool softener, is not a bowel regimen." if softeners else "")
               + " Unless contraindicated, add a stimulant laxative such as senna, or an osmotic laxative.")
    evidence = [f"Active: {p.text}, started {p.start}" for p in opioids + softeners]
    return [_finding(kb, "missing-bowel-regimen", "missing-bowel-regimen", opioids[0].ade_agent, summary, evidence)]


def suspected_hit(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """A platelet fall of half or more from the highest count since heparin started, first seen on heparin days 5 to
    10, while heparin or enoxaparin is still active (ADE, Batch B R2; owner decision 2026-11-30). Day 1 is the first
    heparin order's start date. The fall is dated by the first result at or below the threshold, which stands in for
    the onset the 4Ts timing score uses. The finding asks for the 4Ts score; it does not diagnose HIT."""
    heparins = [p for p in s.prescriptions if kb.is_heparin(p.ade_agent)]
    active = [p for p in s.active_ade() if kb.is_heparin(p.ade_agent)]
    if not heparins or not active:
        return []
    start = min(p.start for p in heparins)
    counts = [x for x in s.lab_series(kb.labs["platelets"]) if x.resulted.date() >= start]
    fraction = kb.thresholds["hit_fall_fraction"]
    first_day, last_day = kb.thresholds["hit_onset_days"]
    peak = None
    for x in counts:
        if peak is None or x.value > peak.value:
            peak = x
            continue
        if x.value <= peak.value * (1 - fraction):
            onset = (x.resulted.date() - start).days + 1
            latest = counts[-1]
            if not first_day <= onset <= last_day or latest.value > peak.value * (1 - fraction):
                return []
            drug = active[0]
            fall = round(100 * (peak.value - latest.value) / peak.value)
            return [_finding(kb, "suspected-hit", "suspected-hit", drug.ade_agent,
                             f"Platelets fell {fall}% (from {peak.value:g} on {peak.resulted:%Y-%m-%d} to "
                             f"{latest.value:g} on {latest.resulted:%Y-%m-%d}), first on day {onset} of heparin, while "
                             f"{kb.display(drug.ade_agent).lower()} is active: suspected heparin-induced "
                             "thrombocytopenia. Calculate the 4Ts score. If it is intermediate or high, ASH 2018 "
                             "recommends stopping heparin and starting a non-heparin anticoagulant; with a low score, "
                             "it recommends against HIT testing and empiric treatment.",
                             [f"Platelets {x.value:g} x10^3/uL on {x.resulted:%Y-%m-%d %H:%M}" for x in counts]
                             + [f"Active: {p.text}, started {p.start}" for p in active])]
    return []


def daptomycin_high_ck(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """Active daptomycin with the latest CK above 1,000 U/L (ADE, Batch B R4). Myopathy symptoms are not charted in a
    structured form, so the rule fires at the lower, symptomatic threshold and states both (owner decision 2026-11-30);
    an active statin is named, since the label suggests considering suspending it."""
    dapto = [p for p in s.active_antimicrobials() if p.agent == "daptomycin"]
    ck = s.lab_series(kb.labs["creatine-kinase"])
    if not dapto or not ck or ck[-1].value <= kb.thresholds["daptomycin_ck"]:
        return []
    latest, high = ck[-1], kb.thresholds["daptomycin_ck_without_symptoms"]
    statins = [p for p in s.active_ade() if kb.drug_class(p.ade_agent) == "statin"]
    summary = (f"CK {latest.value:g} U/L on {latest.resulted:%Y-%m-%d} with daptomycin active. The label says to stop "
               f"daptomycin at CK above {kb.thresholds['daptomycin_ck']:,} U/L (about 5 times the upper limit) with "
               f"unexplained signs or symptoms of myopathy, and above {high:,} U/L (10 times) without symptoms. ")
    summary += ("This level is above both, so the label calls for stopping daptomycin even without symptoms."
                if latest.value > high else "Symptoms are not charted: check for muscle pain or weakness.")
    if statins:
        names = " and ".join(sorted({kb.display(p.ade_agent).lower() for p in statins}))
        summary += f" {names[0].upper() + names[1:]} is also active: the label suggests considering holding it."
    return [_finding(kb, "daptomycin-high-ck", "daptomycin-high-ck", "daptomycin", summary,
                     [f"CK {x.value:g} U/L on {x.resulted:%Y-%m-%d %H:%M}" for x in ck]
                     + [f"Active: {p.text}, started {p.start}" for p in dapto + statins])]


def daptomycin_pneumonia(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """Active daptomycin with pneumonia on the problem list (stewardship, Batch B R5): not indicated for pneumonia."""
    dapto = [p for p in s.active_antimicrobials() if p.agent == "daptomycin"]
    problem = next((x for x in s.problems if kb.has_ade_condition(x.icd10, "pneumonia")), None)
    if not dapto or not problem:
        return []
    return [_finding(kb, "daptomycin-pneumonia", "not-indicated", "daptomycin",
                     f"Daptomycin is active with {problem.title.lower()} on the problem list: the label says daptomycin "
                     "is not indicated for the treatment of pneumonia. If MRSA pneumonia is being treated, the "
                     "ATS/IDSA options are vancomycin or linezolid.",
                     [f"Problem: {problem.title}", f"Active: {dapto[0].text}, started {dapto[0].start}"])]


def drug_interaction(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """A pair from the knowledge base's interaction table, both active (ADE, Batch B R8 and later rows). One finding per
    restricted drug, named after it: it is the drug the label tells the prescriber to change. A row's drugs may be
    antimicrobials (warfarin with an interacting anti-infective, R6) or medication-safety drugs."""
    day = s.as_of.date()
    active = {p.ade_agent or p.agent: p for p in sorted(s.prescriptions, key=lambda p: p.start)
              if (p.ade_agent or p.agent) and p.active_on(day)}
    out = []
    for row in kb.interactions.values():
        drug, with_ = active.get(row["drug"]), active.get(row["with"])
        if not drug or not with_:
            continue
        out.append(_finding(kb, "drug-interaction", "drug-interaction", row["drug"],
                            f"{kb.display(row['drug'])} is active with {kb.display(row['with']).lower()}. {row['text']}",
                            [f"Active: {drug.text}, started {drug.start}", f"Active: {with_.text}, started {with_.start}"],
                            refs=tuple(row["refs"])))
    return out


def linezolid_serotonergic(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """Active linezolid with one or more active serotonergic drugs (ADE, Batch B R3), all named in one finding. The
    serotonergic drugs are the label's classes (SSRIs, SNRIs, tricyclics, buspirone, triptans) and the serotonergic
    opioids (tramadol, fentanyl, methadone, meperidine), marked in the knowledge base."""
    lzd = [p for p in s.active_antimicrobials() if kb.has(p.agent, "serotonergic_interaction")]
    sero = sorted((p for p in s.active_ade() if kb.ade_agents.get(p.ade_agent, {}).get("serotonergic")),
                  key=lambda p: kb.display(p.ade_agent))
    if not lzd or not sero:
        return []
    names = " and ".join(dict.fromkeys(kb.display(p.ade_agent).lower() for p in sero))
    return [_finding(kb, "linezolid-serotonergic", "drug-interaction", lzd[0].agent,
                     f"Linezolid is active with {names}, serotonergic "
                     f"{'drugs' if len(sero) > 1 else 'drug'}. The linezolid label reports serotonin syndrome, "
                     "including fatal cases, with serotonergic agents, and advises considering stopping linezolid or "
                     "the serotonergic drugs.",
                     [f"Active: {p.text}, started {p.start}" for p in lzd + sero])]


def fluoroquinolone_qtc(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """An active fluoroquinolone with the latest QTc above 500 ms, or 60 ms or more above an earlier QTc (ADE, Batch B
    R7; AHA/ACCF 2010's thresholds for prompt action)."""
    fqs = [p for p in s.active_antimicrobials() if kb.agents.get(p.agent, {}).get("qt_label")]
    qtc = s.lab_series(kb.labs["qtc"])
    if not fqs or not qtc:
        return []
    latest, t = qtc[-1], kb.thresholds
    rise = latest.value - min(x.value for x in qtc[:-1]) if len(qtc) > 1 else 0
    if latest.value <= t["qtc_ms"] and rise < t["qtc_rise_ms"]:
        return []
    out = []
    for p in fqs:
        drug = kb.display(p.agent)
        criterion = (f"a rise of {rise:g} ms from an earlier {latest.value - rise:g} ms" if rise >= t["qtc_rise_ms"] else "")
        summary = (f"QTc {latest.value:g} ms on {latest.resulted:%Y-%m-%d}"
                   + (f", {criterion}," if criterion else "")
                   + f" with {drug.lower()} active. The {drug.lower()} label says to avoid it in patients with known "
                   f"prolongation of the QT interval. AHA/ACCF 2010 calls for prompt action, including alternative "
                   f"therapy, when the QTc exceeds {t['qtc_ms']} ms or rises {t['qtc_rise_ms']} ms or more.")
        out.append(_finding(kb, "fluoroquinolone-qtc", "qt-prolongation", p.agent, summary,
                            [f"QTc {x.value:g} ms on {x.resulted:%Y-%m-%d %H:%M}" for x in qtc]
                            + [f"Active: {p.text}, started {p.start}"],
                            refs=(kb.agents[p.agent]["qt_label"], "aha-torsade-2010")))
    return out


def _count(cfu: float) -> str:
    """A colony count as labs report it: the top of the scale (100,000 CFU/mL) is reported as that or more."""
    return f"{cfu:,.0f} CFU/mL" + (" or more" if cfu >= 100000 else "")


def _culture_line(c: Culture) -> str:
    what = c.organism or "no growth"
    count = f", {_count(c.colony_count)}" if c.colony_count is not None else ""
    when = f", resulted {c.resulted:%Y-%m-%d %H:%M}" if c.resulted else ""
    return f"{(c.specimen or 'specimen').capitalize()} culture collected {c.collected:%Y-%m-%d %H:%M}: {what}{count}{when}"


def pregnancy_bacteriuria(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """Pregnancy on the problem list and a final urine isolate at or above 100,000 CFU/mL that no active antimicrobial
    covers (stewardship, Batch B R9; owner decision 2026-11-30: a single uropathogen at that count, group B
    streptococcus included). An isolate counts as covered when it tests susceptible to an active agent, or, for group
    B streptococcus (usually reported without susceptibilities), when the agent is one the knowledge base presumes
    active. Group B streptococcus below the threshold gives a note for intrapartum prophylaxis, not a treat-now
    finding. Without a colony count the rule stays silent."""
    pregnancy = next((p for p in s.problems if "pregnancy" in kb.condition_of(p.icd10)), None)
    if not pregnancy:
        return []
    active = s.active_antimicrobials()
    threshold = kb.thresholds["asb_cfu_per_ml"]
    out = []
    for c in s.final_isolates():
        if c.specimen != "urine" or c.colony_count is None:
            continue
        organism = kb.organisms.get(c.organism_code or "", {})
        gbs = kb.organism_in(c.organism_code, "gbs")
        susceptible = {x.agent for x in c.susceptibilities if x.interpretation == "S"}
        presumed = set(organism.get("presumed_susceptible", [])) if gbs else set()
        covering = [p for p in active if p.agent in susceptible | presumed]
        name = c.organism or organism.get("display") or "Urine isolate"
        evidence = [f"Problem: {pregnancy.title}", _culture_line(c)]
        if c.colony_count >= threshold:
            if covering:
                continue
            on = ("; active antimicrobials it is not reported susceptible to: "
                  + ", ".join(kb.display(p.agent).lower() for p in active)) if active else "; no active antimicrobial"
            summary = (f"Pregnant with {name} in the urine at {_count(c.colony_count)}{on}. IDSA 2019 "
                       "recommends treating bacteriuria in pregnancy, symptoms or not, for 4 to 7 days with an agent "
                       "the isolate is susceptible to and that is safe in pregnancy.")
            refs = ("idsa-asb-2019",)
            if gbs:
                summary += (" Group B streptococcal bacteriuria in pregnancy is also an indication for intrapartum "
                            "antibiotic prophylaxis.")
                refs += ("cdc-gbs-2010",)
            out.append(_finding(kb, "pregnancy-bacteriuria", "untreated-bacteriuria", None, summary,
                                evidence + [f"Active: {p.text}, started {p.start}" for p in active],
                                refs=refs, drug=name))
        elif gbs:
            out.append(_finding(kb, "pregnancy-bacteriuria", "gbs-bacteriuria", None,
                                f"Pregnant with group B streptococcus in the urine at {c.colony_count:,.0f} CFU/mL, "
                                f"below the {threshold:,} CFU/mL treatment threshold: no antibiotic is needed now if "
                                "she has no urinary symptoms, but group B streptococcal bacteriuria at any count is "
                                "an indication for intrapartum antibiotic prophylaxis. Make sure it is on the prenatal "
                                "record.", evidence, variant="gbs", refs=("cdc-gbs-2010",), drug=name))
    return out


def _negative_mrsa_pcr(s: Snapshot, kb: Knowledge) -> tuple[list[Prescription], list[str]] | None:
    """The MRSA nasal PCR case (R10): vancomycin or linezolid active for pneumonia, the latest MRSA nasal PCR not
    detected at least 24 hours ago, and no S. aureus in any final culture (MRSA ends the question; MSSA has its own
    rule). Returns the agents and the evidence, or None."""
    agents = [p for p in s.active_antimicrobials() if p.agent in ("vancomycin", "linezolid")]
    pneumonia = next((x for x in s.problems if kb.has_ade_condition(x.icd10, "pneumonia")), None)
    pcr = s.text_series(kb.labs.get("mrsa-nasal-pcr", []))
    if not agents or not pneumonia or not pcr:
        return None
    latest = pcr[-1]
    if latest.code != kb.result_codes.get("not-detected"):
        return None
    if s.as_of - latest.resulted < timedelta(hours=kb.thresholds["mrsa_pcr_wait_hours"]):
        return None
    if any(kb.organism_in(c.organism_code, "staphylococcus-aureus") for c in s.final_isolates()):
        return None
    evidence = [f"Problem: {pneumonia.title}", f"MRSA nasal PCR {latest.text.lower()} on {latest.resulted:%Y-%m-%d %H:%M}"]
    evidence += [_culture_line(c) for c in s.cultures if c.final]
    return agents, evidence


def mrsa_pcr_negative(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """Vancomycin or linezolid continued in pneumonia 24 hours or more after a negative MRSA nasal PCR, with no MRSA
    in any culture (stewardship, Batch B R10; pneumonia only, owner decision 2026-11-30)."""
    found = _negative_mrsa_pcr(s, kb)
    if not found:
        return []
    agents, evidence = found
    pcr = s.text_series(kb.labs["mrsa-nasal-pcr"])[-1]
    hours = int((s.as_of - pcr.resulted).total_seconds() // 3600)
    return [_finding(kb, "mrsa-pcr-negative", "de-escalation", p.agent,
                     f"MRSA nasal PCR not detected on {pcr.resulted:%Y-%m-%d} ({hours} hours ago) in pneumonia, with "
                     f"no MRSA in any culture, and {kb.display(p.agent).lower()} is still active. ATS/IDSA 2019 advises "
                     f"withholding empiric MRSA coverage when the nasal PCR is negative: consider stopping "
                     f"{kb.display(p.agent).lower()}.",
                     evidence + [f"Active: {p.text}, started {p.start}"]) for p in agents]


# Narrower agents in order, by susceptibility test (LOINC): ampicillin; cefazolin at the systemic breakpoint (76-0, not
# the urinary surrogate 85422-4); ceftriaxone, except for moderate-risk AmpC organisms (owner decision 2026-11-30).
NARROWER = (("ampicillin", "28-1"), ("cefazolin", "76-0"), ("ceftriaxone", "141-2"))


def narrow_to_culture(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """Cefepime, piperacillin-tazobactam or a carbapenem still active 48 hours or more after the last final isolate,
    when every final isolate tests susceptible to a narrower agent (stewardship, Batch B R11). Silent with a source
    that needs anaerobic coverage, with neutropenia, with meningitis, or when any isolate is not susceptible to the
    narrower agent (another isolate needs the broad one). Names the narrowest agent; an oral switch stays with the IV
    to PO module."""
    broad = [p for p in s.active_antimicrobials() if kb.has(p.agent, "broad_spectrum")]
    isolates = s.final_isolates()
    if not broad or not isolates or any(c.resulted is None for c in isolates):
        return []
    conditions = {name for x in s.problems for name in kb.condition_of(x.icd10)}
    if conditions & {"anaerobic-source", "neutropenia", "bacterial-meningitis"}:
        return []
    last = max(c.resulted for c in isolates)
    hours = (s.as_of - last).total_seconds() / 3600
    if hours < kb.thresholds["narrow_after_hours"]:
        return []
    narrow = None
    for agent, loinc in NARROWER:
        if agent == "ceftriaxone" and any(kb.organism_in(c.organism_code, "inducible-ampc") for c in isolates):
            continue
        if all(any(x.loinc == loinc and x.interpretation == "S" for x in c.susceptibilities) for c in isolates):
            narrow = agent
            break
    if not narrow:
        return []
    names = " and ".join(dict.fromkeys(f"{c.organism} ({c.specimen or 'specimen'})" for c in isolates))
    out = []
    for p in broad:
        drug = kb.display(p.agent).lower()
        out.append(_finding(kb, "narrow-to-culture", "de-escalation", p.agent,
                            f"{names} tested susceptible to {kb.display(narrow).lower()}, resulted {int(hours)} hours "
                            f"ago, and {drug} is still active. Narrow to {kb.display(narrow).lower()} (or another "
                            "susceptible narrower agent) unless the patient's course calls for the broader one.",
                            [_culture_line(c) for c in isolates]
                            + [f"{kb.display(narrow)}: S ({c.organism})" for c in isolates]
                            + [f"Active: {p.text}, started {p.start}"]))
    return out


def vancomycin_no_mrsa(s: Snapshot, kb: Knowledge) -> list[Finding]:
    """Vancomycin active on day 4 or later (started 3 or more calendar days before the newest charted time; orders carry
    a date, not a time) with at least one culture, every culture final, and every isolate gram-negative or no growth
    (stewardship, Batch B R12). Silent while a culture is pending, with any gram-positive or unknown organism (S.
    aureus has its own rule), when the latest MRSA nasal PCR detected MRSA, and when the MRSA nasal PCR rule applies,
    which says the same with its own reason."""
    vanco = [p for p in s.active_antimicrobials() if p.agent == "vancomycin"]
    if not vanco or not s.cultures or not all(c.final for c in s.cultures):
        return []
    start = min(p.start for p in s.prescriptions if p.agent == "vancomycin" and p.start <= s.as_of.date())
    days = (s.as_of.date() - start).days
    if days < kb.thresholds["vancomycin_review_days"]:
        return []
    if any(not kb.organism_in(c.organism_code, "gram-negative") for c in s.final_isolates()):
        return []
    pcr = s.text_series(kb.labs.get("mrsa-nasal-pcr", []))
    if pcr and pcr[-1].code == kb.result_codes.get("detected"):
        return []
    if _negative_mrsa_pcr(s, kb):
        return []
    p = vanco[0]
    return [_finding(kb, "vancomycin-no-mrsa", "de-escalation", "vancomycin",
                     f"Vancomycin on day {days + 1} (since {start}) and every culture is final with no MRSA or other "
                     "gram-positive organism. Review whether vancomycin is still needed; if not, stop it.",
                     [_culture_line(c) for c in s.cultures] + [f"Active: {p.text}, started {p.start}"])]


RULES = (bug_drug_mismatch, ampc_third_generation_cephalosporin, mssa_vancomycin, meningitis_listeria,
         double_anaerobic_coverage, duration_review, iv_to_po_switch, duplicate_anticoagulation,
         opioid_cns_depressant, missing_bowel_regimen, suspected_hit, daptomycin_high_ck, daptomycin_pneumonia,
         drug_interaction, linezolid_serotonergic, fluoroquinolone_qtc, pregnancy_bacteriuria, mrsa_pcr_negative,
         narrow_to_culture, vancomycin_no_mrsa)


def evaluate(s: Snapshot, kb: Knowledge, modules: set[str] | None = None) -> list[Finding]:
    """Run every rule; with modules given, keep only findings in those modules."""
    findings = [f for rule in RULES for f in rule(s, kb)]
    return [f for f in findings if modules is None or f.module in modules]
