#!/usr/bin/env python3
"""The rules give exactly each case's expected findings, and each rule stays silent when one fact it needs changes.

Standard library only, so it runs unchanged in pre-commit and CI:  python3 clinical/agent/test_rules.py
"""
import copy
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from lvrules import Knowledge, evaluate, from_case, from_fhir  # noqa: E402

CASES = HERE.parent / "scenarios" / "cases"
FIXTURES = HERE / "fixtures" / "fhir"
SITE_TZ = "America/New_York"   # the cases' offsets; OpenEMR returns UTC
CITATIONS = json.loads((HERE.parent / "scenarios" / "citations.json").read_text())["citations"]
KB = Knowledge.load()


def case(name):
    return json.loads((CASES / f"{name}.json").read_text())


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def fhir_keys(resources, modules):
    return sorted(f.key() for f in evaluate(from_fhir(resources, KB, SITE_TZ), KB, modules))


# Modules case library v2 (#217) added to cases built for another module; the rule tests below read only the modules a
# case was built for, and the library test reads them all.
ADDED_MODULES = {"opioid", "ade"}


def keys(c, modules=None):
    s = from_case(c, KB)
    if modules is None:
        built_for = "opioid" if c["id"].startswith("opioid-") else "ade" if c["id"].startswith("anticoag-") else None
        modules = {m for m in c["modules"] if m not in ADDED_MODULES or m == built_for}
    return sorted(f.key() for f in evaluate(s, KB, modules))


class LibraryTests(unittest.TestCase):
    def test_every_case_gives_exactly_its_expected_findings(self):
        paths = sorted(CASES.glob("*.json"))
        self.assertGreater(len(paths), 0)
        for path in paths:
            c = json.loads(path.read_text())
            expected = sorted((e["module"], e["type"], e["drug"]) for e in c["expected_findings"])
            with self.subTest(case=c["id"]):
                self.assertEqual(keys(c, set(c["modules"])), expected)

    def test_rules_never_read_the_story_or_the_answer(self):
        c = case("cap-levofloxacin-ivpo-01")
        before = keys(c)
        for field in ("story", "expected_findings", "reference_answer", "rationale", "title"):
            c[field] = [] if field == "expected_findings" else ""
        self.assertEqual(keys(c), before)


class KnowledgeTests(unittest.TestCase):
    def test_every_reference_is_in_the_citation_list(self):
        refs = {r for rule in KB.rules.values() for r in rule["refs"]}
        refs |= {r for cond in KB.conditions.values() for r in cond.get("refs", []) + cond.get("duration_refs", [])}
        refs.add("who-meningitis-2025")   # added by the Listeria rule above its own age threshold
        self.assertEqual(refs - set(CITATIONS), set())

    def test_every_product_and_test_names_a_known_agent_where_a_rule_needs_it(self):
        self.assertEqual(set(KB.products.values()) - set(KB.agents), set())
        rule_flags = ("anaerobic", "anaerobic_only", "covers_listeria", "third_generation_cephalosporin",
                      "antistaphylococcal_beta_lactam", "oral_bioequivalent", "qt_label", "serotonergic_interaction",
                      "broad_spectrum")
        for name, agent in KB.agents.items():
            self.assertTrue(set(agent) <= {"display", *rule_flags}, name)

    def test_every_finding_cites_only_what_its_reviewed_case_cites(self):
        # The cases' citations were approved in the owner's clinical review (M2); a rule citing anything else, such
        # as the pneumonia guideline for pyelonephritis (fixed in M6), is a knowledge-base error.
        for path in sorted(CASES.glob("*.json")):
            c = json.loads(path.read_text())
            cited = {r if isinstance(r, str) else r["ref"] for r in c["citations"]}
            for f in evaluate(from_case(c, KB), KB, set(c["modules"])):
                with self.subTest(case=c["id"], rule=f.rule):
                    self.assertEqual(set(f.refs) - cited, set())

    def test_iv_to_po_cites_the_guideline_of_the_condition(self):
        refs = {c: set(evaluate(from_case(case(c), KB), KB, {"iv-to-po"})[0].refs)
                for c in ("cap-levofloxacin-ivpo-01", "pyelo-ivpo-ambiguous-01")}
        self.assertEqual(refs["cap-levofloxacin-ivpo-01"], {"idsa-shea-asp-2016", "ats-idsa-cap-2019"})
        self.assertEqual(refs["pyelo-ivpo-ambiguous-01"], {"idsa-shea-asp-2016", "idsa-cuti-2025-ivpo"})

    def test_ampc_group_is_exactly_idsa_2026_moderate_risk_organisms(self):
        # E. cloacae complex, K. aerogenes (62592009 also carries the former name Enterobacter aerogenes),
        # C. freundii and its complex, H. alvei. Low-risk Serratia, Morganella and Providencia stay out (over-alerting).
        group = {code for code in KB.organisms if KB.organism_in(code, "inducible-ampc")}
        self.assertEqual(group, {"414102007", "62592009", "6265002", "782522004", "76694001"})

    def test_ampc_rule_fires_for_each_moderate_risk_organism(self):
        for code, name in (("62592009", "Klebsiella aerogenes"), ("6265002", "Citrobacter freundii"),
                           ("782522004", "Citrobacter freundii complex"), ("76694001", "Hafnia alvei")):
            c = case("bsi-enterobacter-ampc-01")
            for culture in c["cultures"]:
                culture["organism"] = {"snomed": code, "text": name}
            with self.subTest(organism=name):
                self.assertIn(("stewardship", "suboptimal-agent", "Ceftriaxone"), keys(c))

    def test_ampc_findings_limit_the_ceftriaxone_exception_to_an_empiric_course(self):
        ampc = lambda c: [f for f in evaluate(from_case(c, KB), KB) if f.type == "suboptimal-agent"]
        (f,) = ampc(case("bsi-enterobacter-ampc-01"))                     # febrile on day 2
        self.assertIn("moderate risk of inducible AmpC", f.summary)
        self.assertIn("does not apply yet: fever in the last 24 hours", f.summary)
        self.assertNotIn("may be reasonable", f.summary)
        self.assertIn("idsa-amr-gn-2026", f.refs)
        # Bacteremic but afebrile: IDSA 2026 does not exclude bacteremia, so the exception wording stays.
        c = case("bsi-enterobacter-ampc-01")
        for v in c["vitals"]:
            v["temperature_f"] = 98.6
        (f,) = ampc(c)
        self.assertIn("If it was started empirically, completing the course may be reasonable only if", f.summary)
        self.assertNotIn("does not apply yet", f.summary)
        # Since #212 the AmpC concern is its own finding at every site; IV to PO no longer repeats it.
        (f,) = evaluate(from_case(case("pyelo-enterobacter-ambiguous-01"), KB), KB, {"iv-to-po"})
        self.assertNotIn("AmpC", f.summary)
        (f,) = ampc(case("pyelo-enterobacter-ambiguous-01"))
        self.assertIn("pyelonephritis on ceftriaxone", f.summary)
        self.assertIn("If it was started empirically, completing the course may be reasonable only if", f.summary)
        self.assertIn("Cefepime, adjusted for renal function, is the usual IV alternative", f.summary)

    def test_cuti_caution_only_for_amoxicillin_not_an_oral_third_generation_cephalosporin(self):
        # IDSA 2025 cUTI (owner decision, 2026-11-12): no warning for cefpodoxime after ceftriaxone; caution for amoxicillin.
        caution = "IDSA 2025 advises using amoxicillin cautiously"
        # (pyelo-ivpo-ambiguous-01: ampicillin R, so amoxicillin is never its option)
        summary = lambda c: evaluate(from_case(c, KB), KB, {"iv-to-po"})[0].summary
        self.assertNotIn(caution, summary(case("pyelo-ivpo-ambiguous-01")))
        for gone in ("longer total course", "completing IV", "weaker supporting evidence"):
            self.assertNotIn(gone, summary(case("pyelo-ivpo-ambiguous-01")))
        c = case("pyelo-ivpo-ambiguous-01")
        for s in c["cultures"][0]["susceptibilities"]:
            if s["loinc"] == "28-1":
                s["interpretation"] = "S"
        self.assertIn(caution, summary(c))
        c["problems"] = [{"title": "Community-acquired pneumonia", "diagnosis": "ICD10:J18.9", "begdate": "2026-10-19"}]
        self.assertNotIn(caution, summary(c))                          # the caution is for complicated UTI only

    def test_cap_duration_follows_ats_2025(self):
        c = case("cap-levofloxacin-ivpo-01")
        self.assertNotIn(("stewardship", "duration-review", "Levofloxacin"), keys(c, {"stewardship"}))   # day 4
        c["encounter"]["start"] = "2026-10-20T13:00:00-04:00"
        c["prescriptions"][0]["start"] = "2026-10-21"                  # day 5 at the newest vitals
        (f,) = [f for f in evaluate(from_case(c, KB), KB, {"stewardship"}) if f.type == "duration-review"]
        self.assertIn("ATS 2025 suggests fewer than 5 days (at least 3) once clinically stable in nonsevere", f.summary)
        self.assertEqual(set(f.refs), {"idsa-shea-asp-2016", "ats-cap-2025"})

    def test_who_meningitis_cited_only_above_its_age_threshold(self):
        c = case("meningitis-listeria-gap-01")
        (f,) = evaluate(from_case(c, KB), KB, {"stewardship"})
        self.assertIn("who-meningitis-2025", f.refs)                   # age 67
        born = int(c["patient"]["birth_date"][:4])
        c["patient"]["birth_date"] = str(born + 12) + c["patient"]["birth_date"][4:]   # age 55
        (f,) = evaluate(from_case(c, KB), KB, {"stewardship"})
        self.assertNotIn("who-meningitis-2025", f.refs)
        self.assertIn("lacks Listeria coverage", f.summary)            # IDSA and ESCMID: over 50

    def test_every_finding_carries_its_reviewed_why_line(self):
        for path in sorted(CASES.glob("*.json")):
            c = json.loads(path.read_text())
            for f in evaluate(from_case(c, KB), KB, set(c["modules"])):
                with self.subTest(case=c["id"], rule=f.rule):
                    why = [e for e in f.evidence if e.startswith("Why it matters: ")]
                    self.assertEqual(len(why), 1)
                    self.assertIn(why[0][len("Why it matters: "):],
                                  [w["text"] for k, w in KB.why.items() if k.split("/")[0] == f.rule])

    def test_listeria_finding_states_its_criteria(self):
        (f,) = evaluate(from_case(case("meningitis-listeria-gap-01"), KB), KB, {"stewardship"})
        self.assertIn("(Criterion: age over 50, IDSA 2004 and ESCMID 2016; WHO 2025, age over 60, cited as "
                      "supporting evidence.)", f.summary)
        self.assertFalse(any("riterion" in e for e in f.evidence))   # never as data the model may misread

    def test_every_finding_cites_its_rule_references(self):
        c = case("uti-esbl-mismatch-01")
        for f in evaluate(from_case(c, KB), KB):
            self.assertTrue(f.refs, f.rule)
            self.assertTrue(f.evidence, f.rule)


class RuleBoundaryTests(unittest.TestCase):
    """Each test changes one fact in a case that fires, and the finding must go away (or appear)."""

    def test_mismatch_ignores_a_stopped_drug(self):
        c = case("uti-esbl-mismatch-01")
        c["prescriptions"][0]["end"] = "2026-10-21"
        self.assertNotIn(("stewardship", "bug-drug-mismatch", "Ceftriaxone"), keys(c))   # vancomycin's review stays

    def test_mismatch_ignores_a_pending_culture(self):
        c = case("uti-esbl-mismatch-01")
        culture = c["cultures"][0]
        for k in ("resulted", "organism", "colony_count", "susceptibilities"):
            culture.pop(k)
        culture["status"] = "pending"
        self.assertEqual(keys(c), [])

    def test_ampc_rule_fires_at_every_site_with_site_advice(self):
        # Bacteremia only until #212; since then urine too (owner decision, 2026-11-21).
        def summary(c):
            (f,) = [f for f in evaluate(from_case(c, KB), KB) if f.type == "suboptimal-agent"]
            return f.summary
        c = case("bsi-enterobacter-ampc-01")
        c["cultures"][0]["specimen"] = {"snomed": "122575003", "text": "Urine specimen"}
        self.assertIn("urine (no upper tract source charted) on ceftriaxone", summary(c))   # no urinary problem charted
        self.assertIn("preferred agents are nitrofurantoin or trimethoprim-sulfamethoxazole", summary(c))
        cystitis = summary(case("cystitis-enterobacter-negative-01"))
        self.assertIn("cystitis on ceftriaxone", cystitis)
        self.assertIn("(neither is active on this isolate)", cystitis)               # both resistant on her panel
        self.assertIn("a single dose of an aminoglycoside or cefepime", cystitis)
        c = case("cystitis-enterobacter-negative-01")
        for x in c["cultures"][0]["susceptibilities"]:
            if x.get("loinc") == "516-5":
                x["interpretation"] = "S"
        self.assertIn("(trimethoprim-sulfamethoxazole test susceptible)", summary(c))
        # Blood decides the advice when blood and urine grow the same organism.
        self.assertIn("bacteremia on ceftriaxone", summary(case("bsi-citrobacter-ampc-01")))

    def test_ampc_rule_is_silent_on_cefepime(self):
        c = case("cystitis-enterobacter-negative-01")
        for rx in c["prescriptions"]:
            rx.update(drug="cefepime 1000 MG Injection", rxnorm="1665088")
        self.assertNotIn(("stewardship", "suboptimal-agent", "Cefepime"), keys(c))

    def test_mssa_rule_is_silent_once_a_beta_lactam_is_added(self):
        c = case("bsi-mssa-vancomycin-01")
        c["prescriptions"].append({"drug": "cefazolin 2000 MG Injection", "rxnorm": "1665060",
                                   "start": "2026-10-24", "route": "IV", "instructions": "2 g IV every 8 hours"})
        self.assertEqual(keys(c), [])

    def test_mssa_rule_needs_oxacillin_susceptible(self):
        c = case("bsi-mssa-vancomycin-01")
        for x in c["cultures"][0]["susceptibilities"]:
            if x["loinc"] == "383-0":
                x["interpretation"] = "R"
        self.assertEqual(keys(c), [])

    def test_listeria_rule_is_silent_under_the_age_threshold(self):
        c = case("meningitis-listeria-gap-01")
        c["patient"]["birth_date"] = "1977-02-17"   # 49 on the day
        self.assertEqual(keys(c), [])

    def test_listeria_rule_is_silent_once_ampicillin_is_ordered(self):
        c = case("meningitis-listeria-gap-01")
        KB.products.setdefault("TEST-AMPICILLIN", "ampicillin")
        c["prescriptions"].append({"drug": "ampicillin 2 g", "rxnorm": "TEST-AMPICILLIN", "start": "2026-10-24",
                                   "route": "IV", "instructions": "2 g IV every 4 hours"})
        try:
            self.assertEqual(keys(c), [])
        finally:
            KB.products.pop("TEST-AMPICILLIN")

    def test_listeria_rule_fires_under_50_with_a_risk_factor_and_names_it(self):
        (f,) = evaluate(from_case(case("meningitis-transplant-gap-01"), KB), KB, {"stewardship"})
        self.assertIn("(Criterion: Listeria risk factor on the problem list (organ or stem cell transplant, long-term "
                      "immunosuppressive therapy), ESCMID 2016; WHO 2025, organ or stem cell transplant, long-term "
                      "immunosuppressive therapy, cited as supporting evidence.)", f.summary)
        self.assertEqual(set(f.refs), {"escmid-meningitis-2016", "who-meningitis-2025"})   # IDSA 2004: age only
        self.assertIn("Problem: Kidney transplant status", f.evidence)
        self.assertFalse(any("riterion" in e for e in f.evidence))

    def test_listeria_rule_is_silent_without_the_risk_factor_under_50(self):
        c = case("meningitis-transplant-gap-01")
        c["problems"] = c["problems"][:1]
        self.assertEqual(keys(c), [])

    def test_listeria_rule_ignores_tissue_transplants_skin_cancer_and_who_only_factors(self):
        # Corneal, skin and bone grafts do not need immunosuppression; non-melanoma skin cancer (C44) is not the
        # cancer ESCMID means; pregnancy, end-stage kidney disease, cirrhosis and alcohol use disorder are WHO-only
        # (owner decision 2026-11-12).
        for code in ("Z94.7", "Z94.5", "Z94.6", "C44.01", "O26.891", "Z33.1", "N18.6", "K74.60", "F10.20", "D80.2"):
            c = case("meningitis-transplant-gap-01")
            c["problems"] = c["problems"][:1] + [{"title": "x", "diagnosis": "ICD10:" + code, "begdate": "2020-01-01"}]
            with self.subTest(code=code):
                self.assertEqual(keys(c), [])

    def test_listeria_rule_reads_each_risk_group(self):
        for code in ("Z94.4", "Z94.84", "Z79.52", "Z79.69", "D84.821", "B20", "E10.9", "C91.10", "C50.911", "D83.9"):
            c = case("meningitis-transplant-gap-01")
            c["problems"] = c["problems"][:1] + [{"title": "x", "diagnosis": "ICD10:" + code, "begdate": "2020-01-01"}]
            with self.subTest(code=code):
                self.assertEqual(keys(c), [("stewardship", "missing-empiric-coverage", "Ampicillin")])

    def test_listeria_criteria_combine_age_and_risk_factor(self):
        c = case("meningitis-diabetes-gap-01")
        c["patient"]["birth_date"] = "1960-07-09"   # 66
        (f,) = evaluate(from_case(c, KB), KB, {"stewardship"})
        self.assertIn("(Criterion: age over 50, IDSA 2004 and ESCMID 2016; Listeria risk factor on the problem list "
                      "(diabetes), ESCMID 2016; WHO 2025, age over 60, diabetes, cited as supporting evidence.)",
                      f.summary)
        self.assertEqual(set(f.refs), {"idsa-meningitis-2004", "escmid-meningitis-2016", "who-meningitis-2025"})

    def test_double_anaerobe_rule_is_silent_without_the_second_agent(self):
        c = case("ciai-double-anaerobe-01")
        c["prescriptions"] = [p for p in c["prescriptions"] if p["rxnorm"] != "1659149"]
        self.assertEqual(keys(c), [])

    def test_duration_rule_is_silent_with_a_stop_date(self):
        c = case("cellulitis-duration-01")
        for p in c["prescriptions"]:
            if p["rxnorm"] in ("309114", "198335"):     # cephalexin, and since Batch B (#226) the added TMP-SMX
                p["end"] = "2026-10-26"
        self.assertEqual(keys(c), [])

    def test_duration_rule_is_silent_before_the_review_point(self):
        c = case("cellulitis-duration-01")
        for v in c["vitals"]:
            v["taken"] = v["taken"].replace("2026-10-25", "2026-10-19")
        self.assertEqual(keys(c), [])

    def test_iv_to_po_waits_for_a_fever_inside_the_afebrile_window(self):
        c = case("cap-levofloxacin-ivpo-01")
        c["vitals"][1]["temperature_f"] = 100.5   # 24 hours before the newest vitals
        self.assertEqual(keys(c), [])

    def test_iv_to_po_waits_for_a_normal_heart_rate(self):
        c = case("cap-levofloxacin-ivpo-01")
        c["vitals"][-1]["pulse"] = 112
        self.assertEqual(keys(c), [])

    def test_iv_to_po_is_never_offered_for_s_aureus_bacteremia(self):
        c = case("bsi-mssa-cefazolin-negative-01")
        for v in c["vitals"]:
            v.update(temperature_f=98.4, pulse=80)
        self.assertEqual(keys(c, {"iv-to-po"}), [])

    def test_iv_to_po_without_a_final_isolate_needs_a_bioequivalent_drug(self):
        c = case("pyelo-ivpo-ambiguous-01")
        c["cultures"] = []
        self.assertEqual(keys(c), [])

    def test_iv_to_po_never_offers_the_cefazolin_surrogate_outside_uncomplicated_uti(self):
        # CLSI limits the cefazolin urinary surrogate to uncomplicated UTI (owner decision, 2026-11-12).
        for specimen in ({"snomed": "122575003", "text": "Urine specimen"}, {"snomed": "119297000", "text": "Blood specimen"}):
            c = case("pyelo-ivpo-ambiguous-01")
            c["cultures"][0]["specimen"] = specimen
            for f in evaluate(from_case(c, KB), KB, {"iv-to-po"}):
                self.assertNotIn("cefazolin urinary surrogate", f.summary)

    def test_oral_third_generation_cephalosporin_after_ceftriaxone_in_complicated_uti_only(self):
        caption = "an oral third-generation cephalosporin such as cefpodoxime"
        (f,) = evaluate(from_case(case("pyelo-ivpo-ambiguous-01"), KB), KB, {"iv-to-po"})
        self.assertIn(caption, f.summary)                                  # E. coli, ceftriaxone S, IDSA 2025
        (f,) = evaluate(from_case(case("pyelo-enterobacter-ambiguous-01"), KB), KB, {"iv-to-po"})
        self.assertNotIn(caption, f.summary)                               # AmpC organism: IDSA 2026
        c = case("pyelo-ivpo-ambiguous-01")
        c["problems"] = [{"title": "Community-acquired pneumonia", "diagnosis": "ICD10:J18.9", "begdate": "2026-10-19"}]
        self.assertEqual(keys(c, {"iv-to-po"}), [])                        # not a complicated UTI

    def test_iv_to_po_never_offers_nitrofurantoin(self):
        c = case("pyelo-ivpo-ambiguous-01")
        c["cultures"][0]["susceptibilities"] = [x for x in c["cultures"][0]["susceptibilities"]
                                                if x["loinc"] not in ("85422-4", "141-2")]
        self.assertEqual(keys(c), [])

    def test_iv_to_po_asks_the_pharmacist_to_confirm_oral_intake(self):
        c = case("cap-levofloxacin-ivpo-01")
        (finding,) = evaluate(from_case(c, KB), KB, {"iv-to-po"})
        self.assertIn("Confirm the patient is taking food and drink by mouth", finding.summary)

    def test_as_of_is_the_newest_charted_time(self):
        s = from_case(case("uti-esbl-mismatch-01"), KB)
        self.assertEqual(s.as_of.isoformat(), "2026-10-23T08:00:00-04:00")


class DuplicateAnticoagulationTests(unittest.TestCase):
    """ADE module, changelog #187: two systemic anticoagulants active on the same day."""
    POSITIVE = "anticoag-apixaban-heparin-duplicate-01"
    FINDING = ("ade", "duplicate-anticoagulation", "Heparin")

    def rx(self, c, rxnorm):
        (p,) = [p for p in c["prescriptions"] if p["rxnorm"] == rxnorm]
        return p

    # Since Batch B (#224) the case's heparin is also behind a suspected HIT finding; these tests read the duplicate only.
    def dup(self, c):
        return [k for k in keys(c) if k[1] == "duplicate-anticoagulation"]

    def test_a_switch_without_overlap_is_silent(self):
        c = case(self.POSITIVE)
        self.rx(c, "1364445")["end"] = "2026-11-14"    # apixaban stopped the day heparin starts
        self.assertEqual(self.dup(c), [])

    def test_one_anticoagulant_alone_is_silent(self):
        c = case(self.POSITIVE)
        c["prescriptions"] = [p for p in c["prescriptions"] if p["rxnorm"] != "1798389"]
        self.assertEqual(keys(c), [])

    def test_the_drug_started_last_is_named(self):
        c = case(self.POSITIVE)
        self.rx(c, "1798389")["start"] = "2026-11-13"   # heparin first, apixaban added a day later
        self.assertEqual(self.dup(c), [("ade", "duplicate-anticoagulation", "Apixaban")])

    def test_a_stopped_heparin_order_is_silent(self):
        c = case(self.POSITIVE)
        self.rx(c, "1798389")["end"] = "2026-11-19"     # discontinued on the newest charted day
        self.assertEqual(keys(c), [])

    def test_finding_cites_the_label_and_carries_the_reviewed_reason(self):
        (f,) = [f for f in evaluate(from_case(case(self.POSITIVE), KB), KB, {"ade"})
                if f.type == "duplicate-anticoagulation"]
        self.assertEqual(f.key(), self.FINDING)
        self.assertEqual(f.refs, ("fda-apixaban-label",))
        self.assertTrue(any(e.startswith("Why it matters:") and "bleeding" in e for e in f.evidence))
        self.assertEqual(sum(e.startswith("Active:") for e in f.evidence), 2)

    def test_anticoagulants_never_reach_the_antimicrobial_rules(self):
        s = from_case(case(self.POSITIVE), KB)
        self.assertEqual(s.active_antimicrobials(), [])
        self.assertEqual(sorted(p.ade_agent for p in s.active_ade()), ["apixaban", "heparin"])
        self.assertEqual(keys(case(self.POSITIVE), {"stewardship", "iv-to-po"}), [])

    def test_every_ade_product_names_a_known_ade_agent(self):
        for rxnorm, agent in KB.ade_products.items():
            with self.subTest(rxnorm=rxnorm):
                self.assertIn(agent, KB.ade_agents)
                self.assertNotIn(rxnorm, KB.products)


class OpioidCnsDepressantTests(unittest.TestCase):
    """Opioid stewardship O1, changelog #198: an opioid order with a benzodiazepine or gabapentinoid order."""
    POSITIVE = "opioid-lorazepam-postop-01"

    def swap(self, c, old, rxnorm, drug):
        (p,) = [p for p in c["prescriptions"] if p["rxnorm"] == old]
        p.update(rxnorm=rxnorm, drug=drug)

    def test_a_gabapentinoid_is_its_own_type_with_its_own_labels(self):
        c = case(self.POSITIVE)
        self.swap(c, "197901", "483450", "pregabalin 75 MG Oral Capsule")
        (f,) = evaluate(from_case(c, KB), KB, {"opioid"})
        self.assertEqual(f.key(), ("opioid", "opioid-gabapentinoid", "Pregabalin"))
        self.assertEqual(f.refs, ("fda-oxycodone-label", "fda-gabapentin-label", "fda-pregabalin-label"))
        self.assertTrue(any(e.startswith("Why it matters:") and "respiratory" in e for e in f.evidence))

    def test_the_benzodiazepine_finding_cites_the_opioid_and_benzodiazepine_labels(self):
        (f,) = evaluate(from_case(case(self.POSITIVE), KB), KB, {"opioid"})
        self.assertEqual(f.refs, ("fda-oxycodone-label", "fda-lorazepam-label"))
        self.assertEqual(sum(e.startswith("Active:") for e in f.evidence), 3)    # lorazepam and both opioids

    def test_no_opioid_is_silent(self):
        c = case(self.POSITIVE)
        c["prescriptions"] = [p for p in c["prescriptions"] if p["rxnorm"] not in ("1049621", "897653")]
        self.assertEqual(keys(c), [])

    def test_a_stopped_benzodiazepine_is_silent(self):
        c = case(self.POSITIVE)
        [p for p in c["prescriptions"] if p["rxnorm"] == "197901"][0]["end"] = "2026-11-15"
        self.assertEqual(keys(c), [])

    def test_two_sedatives_give_two_findings(self):
        c = case(self.POSITIVE)
        c["prescriptions"].append({"drug": "gabapentin 300 MG Oral Capsule", "rxnorm": "310431", "start": "2026-11-14",
                                   "route": "PO", "instructions": "300 mg by mouth three times daily"})
        self.assertEqual(keys(c), [("opioid", "opioid-benzodiazepine", "Lorazepam"),
                                   ("opioid", "opioid-gabapentinoid", "Gabapentin")])

    def test_the_home_medication_list_is_not_read(self):
        """Owner decision 2026-11-16, inpatient only: a home benzodiazepine (FHIR intent plan) is not an order."""
        resources = fixture("opioid-gabapentin-preop-negative-01")
        (order,) = [r for r in resources if r["resourceType"] == "MedicationRequest"
                    and r["medicationCodeableConcept"]["coding"][0]["code"] == "1049621"]
        home = copy.deepcopy(order)
        home.update(id="home-lorazepam", intent="plan")
        home["medicationCodeableConcept"] = {"coding": [{"system": "http://www.nlm.nih.gov/research/umls/rxnorm",
                                                         "code": "197901", "display": "lorazepam 1 MG Oral Tablet"}]}
        self.assertEqual(fhir_keys(resources + [home], {"opioid"}), [])
        home["intent"] = "order"
        self.assertEqual(fhir_keys(resources + [home], {"opioid"}),
                         [("opioid", "opioid-benzodiazepine", "Lorazepam")])


class MissingBowelRegimenTests(unittest.TestCase):
    """Opioid stewardship O3, changelog #201: an opioid order with no stimulant or osmotic laxative order."""
    POSITIVE = "opioid-docusate-only-01"

    def positive(self):
        """Mira's chart without the gabapentin case library v2 added (#217), so only this rule speaks."""
        c = case(self.POSITIVE)
        c["prescriptions"] = [p for p in c["prescriptions"] if p["rxnorm"] != "310431"]
        return c

    def test_docusate_alone_is_named_in_the_finding(self):
        (f,) = evaluate(from_case(self.positive(), KB), KB, {"opioid"})
        self.assertEqual(f.key(), ("opioid", "missing-bowel-regimen", "Hydromorphone"))
        self.assertIn("Docusate alone", f.summary)
        self.assertEqual(f.refs, ("shm-opioid-2018",))
        self.assertTrue(any(e.startswith("Why it matters:") and "constipation" in e for e in f.evidence))

    def test_an_osmotic_laxative_counts(self):
        c = self.positive()
        c["prescriptions"].append({"drug": "polyethylene glycol 3350 17000 MG Powder for Oral Solution", "rxnorm": "876193",
                                   "start": "2026-11-14", "route": "PO", "instructions": "17 g by mouth daily"})
        self.assertEqual(keys(c), [])

    def test_diarrhea_on_the_problem_list_keeps_it_silent(self):
        c = self.positive()
        c["problems"].append({"title": "Diarrhea", "diagnosis": "ICD10:R19.7", "begdate": "2026-11-14"})
        self.assertEqual(keys(c), [])

    def test_without_docusate_the_summary_does_not_mention_it(self):
        c = self.positive()
        c["prescriptions"] = [p for p in c["prescriptions"] if p["rxnorm"] != "1115005"]
        (f,) = evaluate(from_case(c, KB), KB, {"opioid"})
        self.assertNotIn("Docusate", f.summary)

    def test_the_first_started_opioid_is_named(self):
        c = self.positive()
        c["prescriptions"].append({"drug": "oxycodone hydrochloride 5 MG Oral Tablet", "rxnorm": "1049621", "start": "2026-11-12",
                                   "route": "PO", "instructions": "5 mg by mouth every 4 hours as needed"})
        self.assertEqual(keys(c), [("opioid", "missing-bowel-regimen", "Oxycodone")])

    def test_a_stopped_laxative_does_not_count(self):
        c = case("opioid-senna-docusate-negative-01")
        [p for p in c["prescriptions"] if p["rxnorm"] == "998740"][0]["end"] = "2026-11-15"
        self.assertEqual(keys(c), [("opioid", "missing-bowel-regimen", "Oxycodone")])


class SuspectedHitTests(unittest.TestCase):
    """ADE module, Batch B R2 (#224): a platelet fall of half or more, first seen on heparin days 5 to 10."""
    HEPARIN = "anticoag-apixaban-heparin-duplicate-01"      # heparin from 2026-11-14; 240 on 11-16, 108 on 11-19
    ENOXAPARIN = "opioid-lorazepam-postop-01"               # enoxaparin from 2026-11-13; 284 on 11-17, 114 on 11-20

    def hit(self, c):
        return [f for f in evaluate(from_case(c, KB), KB, {"ade"}) if f.type == "suspected-hit"]

    def platelets(self, c, day, value):
        (lab,) = [x for x in c["labs"] if x["collected"].startswith(f"2026-11-{day}") and x["order_code"] == "LV-CBC"]
        lab["results"][0]["value"] = str(value)

    def test_the_fall_names_the_heparin_its_size_and_its_day(self):
        (f,) = self.hit(case(self.HEPARIN))
        self.assertEqual(f.key(), ("ade", "suspected-hit", "Heparin"))
        self.assertIn("fell 55% (from 240 on 2026-11-16 to 108 on 2026-11-19), first on day 6 of heparin", f.summary)
        self.assertIn("4Ts", f.summary)
        self.assertEqual(f.refs, ("ash-hit-2018",))

    def test_enoxaparin_counts_as_heparin(self):
        (f,) = self.hit(case(self.ENOXAPARIN))
        self.assertEqual(f.drug, "Enoxaparin")
        self.assertIn("first on day 8", f.summary)

    def test_a_fall_of_less_than_half_is_silent(self):
        c = case(self.HEPARIN)
        self.platelets(c, 19, 130)      # 46% below 240
        self.assertEqual(self.hit(c), [])

    def test_a_fall_before_day_5_is_silent(self):
        c = case(self.HEPARIN)
        for p in c["prescriptions"]:
            if p["rxnorm"] == "1798389":
                p["start"] = "2026-11-16"   # day 4 on 11-19
        self.assertEqual(self.hit(c), [])

    def test_a_fall_after_day_10_is_silent(self):
        c = case(self.HEPARIN)
        for p in c["prescriptions"]:
            if p["rxnorm"] == "1798389":
                p["start"] = "2026-11-09"   # day 11 on 11-19
        self.assertEqual(self.hit(c), [])

    def test_counts_before_heparin_do_not_set_the_peak(self):
        c = case(self.HEPARIN)
        self.platelets(c, 15, 400)      # drawn on day 2 of heparin: counts
        self.assertEqual(len(self.hit(c)), 1)
        for p in c["prescriptions"]:
            if p["rxnorm"] == "1798389":
                p["start"] = "2026-11-16"   # now 11-15 is before heparin and does not count; day 4 on 11-19
        self.assertEqual(self.hit(c), [])

    def test_heparin_stopped_is_silent(self):
        c = case(self.ENOXAPARIN)
        for p in c["prescriptions"]:
            if p["rxnorm"] == "854235":
                p["end"] = "2026-11-20"
        self.assertEqual(self.hit(c), [])

    def test_a_lock_flush_is_not_heparin_exposure(self):
        self.assertFalse(KB.is_heparin("heparin-flush"))
        self.assertTrue(KB.is_heparin("heparin") and KB.is_heparin("enoxaparin"))


class DaptomycinTests(unittest.TestCase):
    """Batch B R4 (ADE: CK above 1,000 U/L) and R5 (stewardship: not indicated for pneumonia), #224. The cases built
    for them come with the Synthea admissions; these tests start from an MSSA bacteremia case moved to daptomycin."""
    BASE = "bsi-mssa-vancomycin-01"

    def dapto(self, ck=None, statin=False, problem=None, stopped=False):
        c = case(self.BASE)
        start = c["encounter"]["start"][:10]
        c["prescriptions"] = [{"drug": "daptomycin 500 MG Injection", "rxnorm": "403920", "start": start, "route": "IV",
                               "instructions": "6 mg/kg IV every 24 hours", **({"end": start} if stopped else {})}]
        if statin:
            c["prescriptions"].append({"drug": "atorvastatin 40 MG Oral Tablet", "rxnorm": "617311", "start": start,
                                       "route": "PO", "instructions": "40 mg by mouth daily"})
        if ck is not None:
            last = max(x["resulted"] for x in c["labs"])
            c["labs"].append({"order_code": "LV-CK", "order_text": "Creatine kinase", "collected": last, "resulted": last,
                              "results": [{"loinc": "2157-6", "text": "Creatine kinase", "value": str(ck), "units": "U/L"}]})
        if problem:
            c["problems"].append(problem)
        return c

    def found(self, c, module):
        return [f for f in evaluate(from_case(c, KB), KB, {module}) if f.drug == "Daptomycin"]

    def test_ck_above_1000_asks_about_symptoms(self):
        (f,) = self.found(self.dapto(ck=1200), "ade")
        self.assertEqual(f.key(), ("ade", "daptomycin-high-ck", "Daptomycin"))
        self.assertIn("CK 1200 U/L", f.summary)
        self.assertIn("check for muscle pain or weakness", f.summary)
        self.assertEqual(f.refs, ("fda-daptomycin-label",))

    def test_ck_above_2000_says_stop_without_symptoms(self):
        (f,) = self.found(self.dapto(ck=2500), "ade")
        self.assertIn("even without symptoms", f.summary)

    def test_ck_at_or_below_1000_is_silent(self):
        self.assertEqual(self.found(self.dapto(ck=1000), "ade"), [])
        self.assertEqual(self.found(self.dapto(), "ade"), [])

    def test_an_active_statin_is_named(self):
        (f,) = self.found(self.dapto(ck=1200, statin=True), "ade")
        self.assertIn("Atorvastatin is also active", f.summary)

    def test_stopped_daptomycin_is_silent(self):
        self.assertEqual(self.found(self.dapto(ck=2500, stopped=True), "ade"), [])

    def test_pneumonia_on_the_problem_list_is_not_indicated(self):
        c = self.dapto(problem={"title": "Pneumonia due to methicillin resistant Staphylococcus aureus",
                                "diagnosis": "ICD10:J15.212", "begdate": "2026-10-20"})
        (f,) = self.found(c, "stewardship")
        self.assertEqual(f.key(), ("stewardship", "not-indicated", "Daptomycin"))
        self.assertIn("vancomycin or linezolid", f.summary)

    def test_bacteremia_without_pneumonia_is_indicated(self):
        self.assertEqual(self.found(self.dapto(), "stewardship"), [])


class DrugInteractionTests(unittest.TestCase):
    """ADE module, Batch B R8 (#224): the interaction table; nirmatrelvir-ritonavir with simvastatin and apixaban."""
    POSITIVE = "anticoag-apixaban-flush-negative-01"

    def found(self, c):
        return sorted((f for f in evaluate(from_case(c, KB), KB, {"ade"}) if f.type == "drug-interaction"),
                      key=lambda f: f.drug)

    def test_one_finding_per_restricted_drug(self):
        apixaban, simvastatin = self.found(case(self.POSITIVE))
        self.assertEqual(apixaban.drug, "Apixaban")
        self.assertEqual(apixaban.refs, ("fda-paxlovid-label", "fda-apixaban-label"))
        self.assertIn("reduce the dose by 50%", apixaban.summary)
        self.assertEqual(simvastatin.refs, ("fda-paxlovid-label",))
        self.assertIn("at least 12 hours before starting it", simvastatin.summary)
        self.assertIn("for 5 days after completing it", simvastatin.summary)

    def test_rosuvastatin_has_no_row(self):
        c = case(self.POSITIVE)
        for p in c["prescriptions"]:
            if p["rxnorm"] == "198211":
                p.update(drug="rosuvastatin 20 MG Oral Tablet", rxnorm="859751")
        self.assertEqual([f.drug for f in self.found(c)], ["Apixaban"])

    def test_without_nirmatrelvir_ritonavir_it_is_silent(self):
        c = case(self.POSITIVE)
        c["prescriptions"] = [p for p in c["prescriptions"] if p["rxnorm"] != "2587898"]
        self.assertEqual(self.found(c), [])

    def test_every_row_names_known_drugs_and_cited_labels(self):
        for name, row in KB.interactions.items():
            with self.subTest(row=name):
                self.assertIn(row["drug"], {**KB.agents, **KB.ade_agents})
                self.assertIn(row["with"], {**KB.agents, **KB.ade_agents})
                self.assertTrue(set(row["refs"]) <= set(KB.rules["drug-interaction"]["refs"]))
                self.assertTrue(row["text"][0].isupper() and row["text"].endswith("."))


class LinezolidSerotonergicTests(unittest.TestCase):
    """ADE module, Batch B R3 (#226): linezolid with serotonergic drugs, all named in one finding."""
    TWO = "ciai-double-anaerobe-01"            # sertraline and tramadol
    ONE = "cellulitis-stop-date-negative-01"   # escitalopram

    def found(self, c):
        return [f for f in evaluate(from_case(c, KB), KB, {"ade"}) if f.rule == "linezolid-serotonergic"]

    def test_every_serotonergic_drug_is_named_in_one_finding(self):
        (f,) = self.found(case(self.TWO))
        self.assertEqual(f.key(), ("ade", "drug-interaction", "Linezolid"))
        self.assertIn("sertraline and tramadol, serotonergic drugs", f.summary)
        self.assertEqual(f.refs, ("fda-linezolid-label",))

    def test_one_drug_is_named_in_the_singular(self):
        (f,) = self.found(case(self.ONE))
        self.assertIn("escitalopram, serotonergic drug.", f.summary)

    def test_without_a_serotonergic_drug_it_is_silent(self):
        c = case(self.ONE)
        c["prescriptions"] = [p for p in c["prescriptions"] if p["rxnorm"] != "349332"]
        self.assertEqual(self.found(c), [])

    def test_a_non_serotonergic_opioid_does_not_count(self):
        c = case(self.ONE)
        for p in c["prescriptions"]:
            if p["rxnorm"] == "349332":
                p.update(drug="oxycodone hydrochloride 5 MG Oral Tablet", rxnorm="1049621")
        self.assertEqual(self.found(c), [])


class WarfarinInteractionTests(unittest.TestCase):
    """ADE module, Batch B R6 (#226): warfarin with an interacting anti-infective, from the interaction table."""
    CASES = {"bsi-ecoli-esbl-mismatch-01": "Fluconazole", "bsi-enterobacter-ampc-01": "Trimethoprim-sulfamethoxazole",
             "cellulitis-duration-01": "Trimethoprim-sulfamethoxazole", "pyelo-matched-negative-01": "Metronidazole"}

    def found(self, c):
        return [f for f in evaluate(from_case(c, KB), KB, {"ade"}) if f.type == "drug-interaction"]

    def test_each_case_names_its_anti_infective_with_option_a_wording(self):
        for name, drug in self.CASES.items():
            with self.subTest(case=name):
                (f,) = self.found(case(name))
                self.assertEqual(f.drug, drug)
                self.assertIn("is active with warfarin", f.summary)
                self.assertIn("consider an empiric warfarin dose reduction", f.summary)
                self.assertIn("monitor INR closely when it starts and when it stops", f.summary)
                self.assertNotIn("%", f.summary)    # option A: no percentage (owner decision, #223)
                self.assertEqual(f.refs[0], "fda-warfarin-label")

    def test_without_warfarin_it_is_silent(self):
        c = case("bsi-enterobacter-ampc-01")
        c["prescriptions"] = [p for p in c["prescriptions"] if p["rxnorm"] != "855332"]
        self.assertEqual(self.found(c), [])


class FluoroquinoloneQtcTests(unittest.TestCase):
    """ADE module, Batch B R7 (#226): a QTc above 500 ms, or 60 ms or more above an earlier QTc."""

    def found(self, c):
        return [f for f in evaluate(from_case(c, KB), KB, {"ade"}) if f.type == "qt-prolongation"]

    def qtc(self, c, value, index=-1):
        [x for x in c["labs"] if x["order_code"] == "LV-ECG"][index]["results"][0]["value"] = str(value)

    def test_above_500_fires_and_cites_the_drug_label(self):
        (f,) = self.found(case("cap-duration-01"))
        self.assertEqual(f.key(), ("ade", "qt-prolongation", "Levofloxacin"))
        self.assertEqual(f.refs, ("fda-levofloxacin-label", "aha-torsade-2010"))
        self.assertIn("QTc 512 ms", f.summary)

    def test_500_exactly_is_silent(self):
        c = case("cap-duration-01")
        self.qtc(c, 500)
        self.assertEqual(self.found(c), [])

    def test_a_rise_of_60_below_500_fires(self):
        (f,) = self.found(case("opioid-senna-docusate-negative-01"))
        self.assertEqual(f.drug, "Ciprofloxacin")
        self.assertIn("a rise of 70 ms from an earlier 425 ms", f.summary)
        self.assertEqual(f.refs, ("fda-ciprofloxacin-label", "aha-torsade-2010"))

    def test_a_rise_of_59_is_silent(self):
        c = case("opioid-senna-docusate-negative-01")
        self.qtc(c, 484)
        self.assertEqual(self.found(c), [])

    def test_a_normal_qtc_is_silent(self):
        self.assertEqual(self.found(case("cap-levofloxacin-ivpo-01")), [])

    def test_without_a_fluoroquinolone_it_is_silent(self):
        c = case("cap-duration-01")
        c["prescriptions"] = []
        self.assertEqual(self.found(c), [])


def by_rule(c, rule):
    return [f for f in evaluate(from_case(c, KB), KB) if f.rule == rule]


AMPICILLIN = {"drug": "ampicillin 1000 MG Injection", "rxnorm": "1721476", "route": "IV", "start": "2026-10-22",
              "instructions": "1 g IV every 6 hours"}
GBS = {"snomed": "43492007", "text": "Streptococcus agalactiae (group B streptococcus)"}


class PregnancyBacteriuriaTests(unittest.TestCase):
    """Stewardship, Batch B R9 (#227): pregnancy with a urine isolate at 100,000 CFU/mL or more that no active agent
    covers. Rue Hartley (row 15) is the negative pair: piperacillin-tazobactam covers her E. coli."""
    BASE = "ciai-piptazo-alone-negative-01"

    def test_a_covered_isolate_is_silent(self):
        self.assertEqual(by_rule(case(self.BASE), "pregnancy-bacteriuria"), [])

    def test_with_no_active_antibiotic_it_fires_and_names_the_organism(self):
        c = case(self.BASE)
        c["prescriptions"][0]["end"] = "2026-10-23"
        (f,) = by_rule(c, "pregnancy-bacteriuria")
        self.assertEqual(f.key(), ("stewardship", "untreated-bacteriuria", "Escherichia coli"))
        self.assertIn("100,000 CFU/mL or more; no active antimicrobial", f.summary)
        self.assertIn("4 to 7 days", f.summary)
        self.assertEqual(f.refs, ("idsa-asb-2019",))

    def test_an_active_agent_the_isolate_is_not_susceptible_to_does_not_cover_it(self):
        c = case(self.BASE)
        for x in c["cultures"][0]["susceptibilities"]:
            if x["loinc"] == "412-7":
                x["interpretation"] = "R"
        (f,) = by_rule(c, "pregnancy-bacteriuria")
        self.assertIn("not reported susceptible to: piperacillin-tazobactam", f.summary)

    def test_without_pregnancy_it_is_silent(self):
        c = case(self.BASE)
        c["prescriptions"][0]["end"] = "2026-10-23"
        c["problems"] = [x for x in c["problems"] if not x["diagnosis"].startswith("ICD10:Z3A")]
        self.assertEqual(by_rule(c, "pregnancy-bacteriuria"), [])

    def test_below_the_threshold_or_without_a_count_it_is_silent(self):
        for count in ("50000", None):
            c = case(self.BASE)
            c["prescriptions"][0]["end"] = "2026-10-23"
            if count:
                c["cultures"][0]["colony_count"]["value"] = count
            else:
                c["cultures"][0].pop("colony_count")
            with self.subTest(count=count):
                self.assertEqual(by_rule(c, "pregnancy-bacteriuria"), [])

    def test_gbs_at_the_threshold_untreated_also_names_intrapartum_prophylaxis(self):
        c = case(self.BASE)
        c["prescriptions"][0]["end"] = "2026-10-23"
        c["cultures"][0]["organism"] = GBS
        c["cultures"][0]["susceptibilities"] = []
        (f,) = by_rule(c, "pregnancy-bacteriuria")
        self.assertEqual(f.type, "untreated-bacteriuria")
        self.assertIn("intrapartum antibiotic prophylaxis", f.summary)
        self.assertEqual(f.refs, ("idsa-asb-2019", "cdc-gbs-2010"))

    def test_gbs_without_susceptibilities_is_covered_by_a_presumed_active_beta_lactam(self):
        c = case(self.BASE)
        c["prescriptions"][0]["end"] = "2026-10-23"
        c["prescriptions"].append(AMPICILLIN)
        c["cultures"][0]["organism"] = GBS
        c["cultures"][0]["susceptibilities"] = []
        self.assertEqual(by_rule(c, "pregnancy-bacteriuria"), [])

    def test_gbs_below_the_threshold_gives_the_intrapartum_note(self):
        c = case(self.BASE)
        c["cultures"][0]["organism"] = GBS
        c["cultures"][0]["susceptibilities"] = []
        c["cultures"][0]["colony_count"]["value"] = "20000"
        (f,) = by_rule(c, "pregnancy-bacteriuria")
        self.assertEqual(f.type, "gbs-bacteriuria")
        self.assertIn("no antibiotic is needed now", f.summary)
        self.assertIn("Streptococcus agalactiae (group B streptococcus), 20,000 CFU/mL, resulted", " ".join(f.evidence))
        self.assertNotIn("20,000 CFU/mL or more", " ".join(f.evidence))
        self.assertEqual(f.refs, ("cdc-gbs-2010",))
        self.assertIn("Why it matters: " + KB.why["pregnancy-bacteriuria/gbs"]["text"], f.evidence)


def pneumonia_on_vancomycin():
    """Ada Wong (row 32) with pneumonia instead of pyelonephritis: vancomycin, a negative MRSA nasal PCR 61 hours
    before the newest charted time, and an E. coli urine culture."""
    c = case("uti-esbl-mismatch-01")
    c["problems"] = [{"title": "Community-acquired pneumonia", "diagnosis": "ICD10:J18.9", "begdate": "2026-10-20"}]
    return c


def pcr(c):
    return c["labs"][-1]["results"][0]


class MrsaPcrNegativeTests(unittest.TestCase):
    """Stewardship, Batch B R10 (#227): vancomycin or linezolid in pneumonia 24 hours or more after a negative MRSA
    nasal PCR, with no MRSA in any culture."""

    def test_pneumonia_with_a_negative_pcr_fires_instead_of_the_vancomycin_review(self):
        c = pneumonia_on_vancomycin()
        (f,) = by_rule(c, "mrsa-pcr-negative")
        self.assertEqual(f.key(), ("stewardship", "de-escalation", "Vancomycin"))
        self.assertIn("MRSA nasal PCR not detected on 2026-10-20 (61 hours ago)", f.summary)
        self.assertEqual(by_rule(c, "vancomycin-no-mrsa"), [])

    def test_outside_pneumonia_it_is_silent(self):
        self.assertEqual(by_rule(case("uti-esbl-mismatch-01"), "mrsa-pcr-negative"), [])

    def test_a_detected_pcr_is_silent_and_keeps_vancomycin(self):
        c = pneumonia_on_vancomycin()
        pcr(c).update(value="Detected", snomed="260373001")
        self.assertEqual(by_rule(c, "mrsa-pcr-negative"), [])
        self.assertEqual(by_rule(c, "vancomycin-no-mrsa"), [])

    def test_less_than_24_hours_after_the_pcr_is_silent(self):
        c = pneumonia_on_vancomycin()
        c["labs"][-1].update(collected="2026-10-22T09:00:00-04:00", resulted="2026-10-22T09:00:00-04:00")
        self.assertEqual(by_rule(c, "mrsa-pcr-negative"), [])      # 23 hours before 08:00 on 10-23

    def test_linezolid_counts(self):
        c = pneumonia_on_vancomycin()
        c["prescriptions"][1].update(drug="linezolid 600 MG Oral Tablet", rxnorm="311347", route="PO")
        (f,) = by_rule(c, "mrsa-pcr-negative")
        self.assertEqual(f.drug, "Linezolid")

    def test_s_aureus_in_a_culture_is_silent(self):
        c = pneumonia_on_vancomycin()
        c["cultures"][0]["organism"] = {"snomed": "417943000", "text": "Methicillin susceptible Staphylococcus aureus"}
        self.assertEqual(by_rule(c, "mrsa-pcr-negative"), [])


def broad_course(agent=("piperacillin 4000 MG / tazobactam 500 MG Injection", "1659149")):
    """Ada Wong's chart on a broad agent alone: E. coli in the urine resistant to ampicillin and cefazolin,
    susceptible to ceftriaxone, resulted 48 hours before the newest charted time."""
    c = case("uti-esbl-mismatch-01")
    c["prescriptions"] = [{"drug": agent[0], "rxnorm": agent[1], "route": "IV", "start": "2026-10-20",
                           "instructions": "IV"}]
    cu = c["cultures"][0]
    cu["resulted"] = "2026-10-21T08:00:00-04:00"
    cu["susceptibilities"] = [
        {"loinc": "28-1", "drug": "Ampicillin", "mic": ">=32", "units": "ug/mL", "interpretation": "R"},
        {"loinc": "76-0", "drug": "Cefazolin", "mic": ">=64", "units": "ug/mL", "interpretation": "R"},
        {"loinc": "141-2", "drug": "Ceftriaxone", "mic": "<=1", "units": "ug/mL", "interpretation": "S"},
        {"loinc": "412-7", "drug": "Piperacillin+Tazobactam", "mic": "<=4", "units": "ug/mL", "interpretation": "S"}]
    return c


def set_test(c, loinc, interpretation, culture=0):
    for x in c["cultures"][culture]["susceptibilities"]:
        if x["loinc"] == loinc:
            x["interpretation"] = interpretation
            return
    c["cultures"][culture]["susceptibilities"].append(
        {"loinc": loinc, "drug": loinc, "mic": "1", "units": "ug/mL", "interpretation": interpretation})


class NarrowToCultureTests(unittest.TestCase):
    """Stewardship, Batch B R11 (#227): a broad agent 48 hours or more after a final isolate susceptible to a narrower
    agent (ampicillin, cefazolin at the systemic breakpoint, ceftriaxone except for moderate-risk AmpC organisms)."""

    def test_48_hours_after_the_result_it_names_the_narrowest_agent(self):
        (f,) = by_rule(broad_course(), "narrow-to-culture")
        self.assertEqual(f.key(), ("stewardship", "de-escalation", "Piperacillin-tazobactam"))
        self.assertIn("Escherichia coli (urine) tested susceptible to ceftriaxone, resulted 48 hours ago", f.summary)
        self.assertIn("Narrow to ceftriaxone", f.summary)

    def test_before_48_hours_it_is_silent(self):
        c = broad_course()
        c["cultures"][0]["resulted"] = "2026-10-21T08:30:00-04:00"
        self.assertEqual(by_rule(c, "narrow-to-culture"), [])

    def test_ampicillin_then_cefazolin_come_first(self):
        c = broad_course()
        set_test(c, "76-0", "S")
        (f,) = by_rule(c, "narrow-to-culture")
        self.assertIn("Narrow to cefazolin", f.summary)
        set_test(c, "28-1", "S")
        (f,) = by_rule(c, "narrow-to-culture")
        self.assertIn("Narrow to ampicillin", f.summary)

    def test_the_cefazolin_urinary_surrogate_does_not_count(self):
        c = broad_course()
        set_test(c, "85422-4", "S")
        (f,) = by_rule(c, "narrow-to-culture")
        self.assertIn("Narrow to ceftriaxone", f.summary)

    def test_cefepime_counts(self):
        (f,) = by_rule(broad_course(("cefepime 2000 MG Injection", "1665088")), "narrow-to-culture")
        self.assertEqual(f.drug, "Cefepime")

    def test_a_moderate_risk_ampc_organism_is_not_narrowed_to_ceftriaxone(self):
        c = broad_course()
        c["cultures"][0]["organism"] = {"snomed": "414102007", "text": "Enterobacter cloacae complex"}
        self.assertEqual(by_rule(c, "narrow-to-culture"), [])

    def test_an_anaerobic_source_or_neutropenia_keeps_it_silent(self):
        for code, title in (("K35.80", "Acute appendicitis"), ("D70.9", "Neutropenia"),
                            ("E11.621", "Diabetic foot ulcer")):
            c = broad_course()
            c["problems"].append({"title": title, "diagnosis": f"ICD10:{code}", "begdate": "2026-10-20"})
            with self.subTest(problem=title):
                self.assertEqual(by_rule(c, "narrow-to-culture"), [])

    def test_another_isolate_that_needs_the_broad_agent_keeps_it_silent(self):
        c = broad_course()
        blood = copy.deepcopy(c["cultures"][0])
        blood.update(order_code="600-7", order_text="Bacteria identified in Blood by Culture",
                     specimen={"snomed": "119297000", "text": "Blood specimen"})
        blood.pop("colony_count")
        c["cultures"].append(blood)
        self.assertEqual(len(by_rule(c, "narrow-to-culture")), 1)   # both susceptible
        set_test(c, "141-2", "R", culture=1)
        self.assertEqual(by_rule(c, "narrow-to-culture"), [])

    def test_a_narrow_agent_is_not_flagged(self):
        self.assertEqual(by_rule(case("uti-esbl-mismatch-01"), "narrow-to-culture"), [])


class VancomycinNoMrsaTests(unittest.TestCase):
    """Stewardship, Batch B R12 (#227): vancomycin on day 4 or later with every culture final and no gram-positive
    organism. Ada Wong (row 32) and Gil Barrett (row 23) fire."""

    def test_day_4_with_a_gram_negative_isolate_fires(self):
        (f,) = by_rule(case("uti-esbl-mismatch-01"), "vancomycin-no-mrsa")
        self.assertEqual(f.key(), ("stewardship", "de-escalation", "Vancomycin"))
        self.assertIn("Vancomycin on day 4 (since 2026-10-20)", f.summary)

    def test_no_growth_everywhere_fires(self):
        (f,) = by_rule(case("meningitis-young-negative-01"), "vancomycin-no-mrsa")
        self.assertIn("Vancomycin on day 6", f.summary)

    def test_day_3_is_silent(self):
        c = case("uti-esbl-mismatch-01")
        c["vitals"].pop()
        self.assertEqual(by_rule(c, "vancomycin-no-mrsa"), [])

    def test_a_pending_culture_is_silent(self):
        c = case("meningitis-young-negative-01")
        for k in ("resulted", "no_growth"):
            c["cultures"][1].pop(k)
        c["cultures"][1]["status"] = "pending"
        self.assertEqual(by_rule(c, "vancomycin-no-mrsa"), [])

    def test_a_gram_positive_or_unknown_organism_is_silent(self):
        for organism in ({"snomed": "78065002", "text": "Enterococcus faecalis"},
                         {"snomed": "9861002", "text": "Streptococcus pneumoniae"}):
            c = case("uti-esbl-mismatch-01")
            c["cultures"][0]["organism"] = organism
            with self.subTest(organism=organism["text"]):
                self.assertEqual(by_rule(c, "vancomycin-no-mrsa"), [])

    def test_without_any_culture_it_is_silent(self):
        c = case("uti-esbl-mismatch-01")
        c["cultures"] = []
        self.assertEqual(by_rule(c, "vancomycin-no-mrsa"), [])

    def test_a_detected_mrsa_pcr_is_silent(self):
        c = case("uti-esbl-mismatch-01")
        pcr(c).update(value="Detected", snomed="260373001")
        self.assertEqual(by_rule(c, "vancomycin-no-mrsa"), [])


class CodedResultTests(unittest.TestCase):
    def test_a_coded_result_is_read_from_the_case_and_a_number_stays_a_lab(self):
        s = from_case(case("uti-esbl-mismatch-01"), KB)
        (x,) = s.text_results
        self.assertEqual((x.loinc, x.code, x.text), ("90001-9", "260415000", "Not detected"))
        self.assertNotIn("90001-9", {lab.loinc for lab in s.labs})

    def test_a_colony_count_with_a_comparator_or_comma_is_a_number(self):
        from lvrules.snapshot import colony_count
        self.assertEqual([colony_count(v) for v in (">100000", "> 100000", "10,000", ">=1000", "many")],
                         [100000, 100000, 10000, 1000, None])


class FhirAdapterTests(unittest.TestCase):
    """The same rules over OpenEMR's FHIR read-back of each case (fixtures/fhir, recorded with patches 0001 and 0002
    and the loader's start dates) give the same snapshot and the same findings as over the case file."""

    def test_every_case_has_a_fixture(self):
        self.assertEqual(sorted(p.stem for p in FIXTURES.glob("*.json")), sorted(p.stem for p in CASES.glob("*.json")))

    def test_every_fixture_gives_the_case_file_findings(self):
        for path in sorted(CASES.glob("*.json")):
            c = json.loads(path.read_text())
            with self.subTest(case=c["id"]):
                self.assertEqual(fhir_keys(fixture(c["id"]), set(c["modules"])), keys(c, set(c["modules"])))

    def test_every_fixture_gives_the_case_file_snapshot(self):
        def rx(s):
            return sorted((p.agent or "", p.route, p.start, p.active_on(s.as_of.date())) for p in s.prescriptions)

        def cultures(s):
            return sorted((c.specimen, c.final, c.organism_code or "", c.collected, c.resulted, c.colony_count or 0,
                           sorted((x.loinc, x.interpretation) for x in c.susceptibilities)) for c in s.cultures)

        def vitals(s):
            return [(v.taken, v.temperature_f, v.pulse, v.respiration, v.oxygen_saturation, v.systolic)
                    for v in s.vitals]

        def labs(s):
            return sorted((x.loinc, x.value, x.resulted) for x in s.labs)

        def coded(s):
            return sorted((x.loinc, x.code or "", x.text, x.resulted) for x in s.text_results)

        for path in sorted(CASES.glob("*.json")):
            c = json.loads(path.read_text())
            a, b = from_case(c, KB), from_fhir(fixture(c["id"]), KB, SITE_TZ)
            with self.subTest(case=c["id"]):
                self.assertEqual((a.as_of, a.encounter_start, a.birth_date), (b.as_of, b.encounter_start, b.birth_date))
                self.assertEqual(rx(a), rx(b))
                self.assertEqual(sorted(p.icd10 for p in a.problems), sorted(p.icd10 for p in b.problems))
                self.assertEqual(cultures(a), cultures(b))
                self.assertEqual(vitals(a), vitals(b))
                self.assertEqual(labs(a), labs(b))
                self.assertEqual(coded(a), coded(b))

    def test_dates_are_judged_in_the_site_time_zone(self):
        # The newest charted time is 23:35 in New York, 03:35 the next day in UTC.
        s = from_fhir(fixture("meningitis-listeria-gap-01"), KB, SITE_TZ)
        self.assertEqual(s.as_of.isoformat(), "2026-10-24T23:35:00-04:00")
        self.assertEqual(from_fhir(fixture("meningitis-listeria-gap-01"), KB, "UTC").as_of.date().isoformat(),
                         "2026-10-25")

    def test_a_social_history_observation_does_not_move_the_newest_charted_time(self):
        # OpenEMR dates the smoking status by when the history was saved: for a loaded chart, the load (#204).
        resources = fixture("pyelo-ivpo-ambiguous-01")
        before = from_fhir(resources, KB, SITE_TZ).as_of
        resources.append({"resourceType": "Observation", "status": "final", "effectiveDateTime": "2026-11-16T18:44:00+00:00",
                          "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                                    "code": "social-history"}]}],
                          "code": {"coding": [{"system": "http://loinc.org", "code": "72166-2"}]}})
        self.assertEqual(from_fhir(resources, KB, SITE_TZ).as_of, before)
        self.assertEqual(fhir_keys(resources, {"stewardship", "iv-to-po"}), fhir_keys(fixture("pyelo-ivpo-ambiguous-01"),
                                                                                    {"stewardship", "iv-to-po"}))

    def test_without_problem_codes_the_condition_rules_stay_silent(self):
        # What unpatched OpenEMR 8.4.1 returns: problems as text only (docs/upstream/openemr-8.4.1.md, item 9).
        resources = fixture("meningitis-listeria-gap-01")
        for r in resources:
            if r["resourceType"] == "Condition":
                r["code"].pop("coding", None)
        self.assertEqual(fhir_keys(resources, {"stewardship"}), [])

    def test_a_prescription_without_a_start_date_is_left_out(self):
        resources = fixture("uti-esbl-mismatch-01")
        for r in resources:
            if r["resourceType"] == "MedicationRequest":
                r.pop("authoredOn")
        self.assertEqual(from_fhir(resources, KB, SITE_TZ).prescriptions, [])

    def test_a_dosage_bounds_period_wins_over_authored_on(self):
        resources = fixture("cellulitis-duration-01")
        for r in resources:
            if r["resourceType"] == "MedicationRequest" and r["status"] == "active":
                r["dosageInstruction"][0]["timing"] = {"repeat": {"boundsPeriod": {"start": "2026-10-16",
                                                                                   "end": "2026-10-21"}}}
        self.assertEqual(fhir_keys(resources, {"stewardship"}), [])   # stopped by day 12: nothing to review

    def test_a_completed_order_is_not_active(self):
        resources = fixture("bsi-mssa-vancomycin-01")
        for r in resources:
            if r["resourceType"] == "MedicationRequest":
                r["status"] = "completed"
        self.assertEqual(fhir_keys(resources, {"stewardship", "iv-to-po"}), [])

    def test_a_temperature_in_celsius_is_converted(self):
        resources = fixture("pyelo-matched-negative-01")   # febrile at 101.6 F: no IV to PO
        for r in resources:
            if r["resourceType"] == "Observation" and r["code"]["coding"][0]["code"] == "8310-5":
                f = r["valueQuantity"]["value"]
                r["valueQuantity"] = {"value": round((f - 32) * 5 / 9, 2), "unit": "Cel", "code": "Cel",
                                      "system": "http://unitsofmeasure.org"}
        s = from_fhir(resources, KB, SITE_TZ)
        self.assertEqual(max(s.vitals, key=lambda v: v.taken).temperature_f, 101.6)

    def test_no_growth_is_a_final_culture_without_an_isolate(self):
        resources = fixture("uti-esbl-mismatch-01")
        for r in resources:
            if r["resourceType"] == "Observation" and r.get("valueString", "").startswith("112283007"):
                r["valueString"] = "264868006 (No growth)"
        s = from_fhir(resources, KB, SITE_TZ)
        self.assertEqual([(c.final, c.organism_code) for c in s.cultures], [(True, None)])
        # No isolate, so no mismatch; a final culture with no growth leaves vancomycin's review (#227).
        self.assertEqual(fhir_keys(resources, {"stewardship"}), [("stewardship", "de-escalation", "Vancomycin")])


if __name__ == "__main__":
    unittest.main()
