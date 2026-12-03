# LocumView clinical rules (Phase 9 lite M4)

The deterministic part of the agent service in [ADR 0017](../../docs/adr/0017-clinical-ai-workspace-architecture.md)
and plan M4 ([docs/plans/phase9-lite-and-review-workspace.md](../../docs/plans/phase9-lite-and-review-workspace.md)):
rules decide what is flagged; the local model only explains a finding, never adds or removes one. The rules and the
explanation guard use the standard library only, so their tests run unchanged in pre-commit and CI.

```fish
python3 clinical/agent/test_rules.py      # every case's expected findings, and each rule's boundaries (no packages)
python3 clinical/agent/test_explain.py    # the explanation guard over every case's findings, against a fake model
clinical/agent/run.sh test                # the service's tests too, in the pinned Python image (CI runs the same)
SITE_TZ=America/New_York clinical/agent/run.sh serve     # the service on http://127.0.0.1:8090, for local tests
```

## The service

`service.py` is the agent service of ADR 0017 (FastAPI). The clinical app's gateway reads the launched patient's chart
from the EHR and posts it to `POST /v1/findings` as `{"resources": [...]}`; the service returns each finding with its
evidence and its references (title, source, PubMed id or DOI), the knowledge-base version and the snapshot's "now".
It holds no EHR credential (owner decision, 2026-11-09); its only outbound request is to the model server, for
explanations. It refuses a request without exactly one Patient and an Encounter,
with unknown modules, or with more than 5,000 resources, and does not echo chart content in errors. `GET /healthz`
reports the knowledge-base version. Settings: `SITE_TZ` (required), `KNOWLEDGE_FILE`, `CITATIONS_FILE`, `OLLAMA_URL`
and `MODEL_FILE`. Packages: `requirements.txt` (FastAPI and Uvicorn, hash-pinned, taken from the gateway's),
`requirements-test.txt` (httpx for the test client). Image: `clinical/images/agent/`; deployment:
`k8s/clinical/agent.yaml`.

## Explanations

`POST /v1/explanations` takes the same request as `/v1/findings`, runs the same rules, and has the local model
(`explain.py`) explain each finding the rules made. Nobody can ask it to explain a finding of their own: the gateway
sends only the chart. Owner decisions, 2026-11-09: `gemma4:26b` on the existing Ollama server, and explanations load
after the findings, so a slow or missing model never holds the findings back.

- **What the model sees:** one finding: its type, drug, summary, the data the rule used and its references' titles.
  Never the chart.
- **Pinned:** `model.json` names the model, its digest, the prompt file (`prompts/explain-v2.txt`; v1 kept as it was) and the
  generation options (temperature 0, a fixed seed). The service refuses to explain (503) unless the Ollama server's
  copy of the model has that digest, so an evaluation build's explanations come from one known model. A new prompt is
  a new file, and `model.json` points at it.
- **Guard:** an explanation is shown only if every number in it and every antimicrobial it names is already in the
  finding; antimicrobials are caught by their name stems, so one the knowledge base does not list is caught too,
  while classes (cephalosporins, carbapenems) are allowed. A reply that fails is withheld, never repaired; the app
  says so and the finding stands. It is a floor, not proof that the prose is right: a pharmacist reads it against the
  data shown beside it.
- **Reply:** per finding `status` `ok` with `text`, `withheld` with `reason`, or `unavailable`, plus the model's name,
  digest and prompt.

## How it fits together

- `lvrules/snapshot.py`: the patient snapshot the rules read, and `from_case`, which builds it from a case file
  (chart data only: never the story, the expected findings or the reference answer).
- `lvrules/fhir.py`: `from_fhir`, which builds the same snapshot from the FHIR resources the app gateway returns
  from OpenEMR, converting times to the site's time zone. The tests check that every case gives the same snapshot
  and the same findings both ways, so the case tests stand for the runtime.
- `fixtures/fhir/`: each case's FHIR read-back from a local OpenEMR (the M1 spike with patches 0001 and 0002, loaded
  by `clinical/scenarios/load.py`), with server ids and timestamps removed by `clinical/spike/readback.py` and
  trimmed by `fixtures/slim.py`. Re-record them after a change to a case, the loader or the OpenEMR patches.
- `lvrules/rules.py`: one function per rule. Each finding carries its evidence (the data points it used) and the
  references it rests on, by key in [`../scenarios/citations.json`](../scenarios/citations.json).
- `knowledge/antimicrobials.json`: the versioned knowledge base: agents and their properties, RxNorm products, the
  drugs the ADE monitoring and opioid stewardship rules read (`ade_agents`, `ade_products`: anticoagulants, opioids,
  benzodiazepines and gabapentinoids, kept apart from the antimicrobials so no stewardship rule sees them). The rules read
  inpatient orders only: the FHIR adapter skips the home medication list (intent `plan`; owner decision, #198),
  susceptibility tests by LOINC, organisms and specimens by SNOMED CT, conditions by ICD-10-CM prefix, thresholds, and
  each rule's references. Raise `version` on every change.

"Now" is the newest charted time in the snapshot, never the wall clock, so a case gives the same answer every time. Only vital signs, laboratory results, specimen collections and orders count: OpenEMR dates the smoking
status by when the history was saved, which for a loaded chart is the load (changelog #204).

Explanations are kept in memory (`explain.py`, changelog #193): the same finding with the same model, prompt and
options is explained once and then served from memory, so reopening a patient does not run the model again; any change
to the finding or the model makes a new one. The memory is lost when the service restarts.

## Rules

| Rule | Module, finding type | Fires when | References |
|---|---|---|---|
| `bug-drug-mismatch` | stewardship, bug-drug-mismatch | An active antimicrobial tests R against a final isolate | clsi-m100, idsa-shea-asp-2016 |
| `ampc-third-generation-cephalosporin` | stewardship, suboptimal-agent | A third-generation cephalosporin for a blood or urine isolate at moderate risk of inducible AmpC (#212) | idsa-amr-gn-2026 |
| `mssa-vancomycin` | stewardship, de-escalation | Vancomycin for oxacillin-susceptible *S. aureus* in blood, with no anti-staphylococcal beta-lactam active | idsa-crbsi-2009 |
| `meningitis-listeria` | stewardship, missing-empiric-coverage | Empiric therapy for bacterial meningitis (ICD-10 G00) without a Listeria-active agent, at age 50 or over (IDSA 2004, ESCMID 2016) or with a Listeria risk factor on the problem list (ESCMID 2016) | idsa-meningitis-2004 (age only), escmid-meningitis-2016; who-meningitis-2025 as supporting evidence |
| `double-anaerobic-coverage` | stewardship, redundant-coverage | An anaerobe-only agent (metronidazole) beside another agent that covers anaerobes | idsa-ciai-2010 |
| `duration-review` | stewardship, duration-review | An active course with no stop date past the review point for cellulitis or pneumonia | idsa-shea-asp-2016 and the condition's guideline |
| `iv-to-po-switch` | iv-to-po, iv-to-po-switch | An IV antimicrobial, a stable patient (newest vitals within limits, no fever for 24 hours) and an oral option the data supports | idsa-shea-asp-2016 and the guideline of each charted condition (pneumonia: ats-idsa-cap-2019; pyelonephritis: idsa-cuti-2025) |
| `duplicate-anticoagulation` | ade, duplicate-anticoagulation | Two different systemic anticoagulants active on the same day (a heparin lock flush does not count); names the one started last | the labels of the drugs involved |
| `opioid-cns-depressant` | opioid, opioid-benzodiazepine or opioid-gabapentinoid | An active opioid with an active benzodiazepine or gabapentinoid; names the sedative | fda-oxycodone-label and the sedative's label |
| `missing-bowel-regimen` | opioid, missing-bowel-regimen | An active opioid with no stimulant or osmotic laxative (docusate alone does not count; silent with diarrhea on the problem list) | shm-opioid-2018 |
| `suspected-hit` | ade, suspected-hit | Heparin or enoxaparin active, and platelets at or below half the highest count since heparin started, first on heparin days 5 to 10 (Batch B R2) | ash-hit-2018 |
| `daptomycin-high-ck` | ade, daptomycin-high-ck | Daptomycin active and the latest CK above 1,000 U/L; states the label's 2,000 U/L threshold without symptoms and names an active statin (Batch B R4) | fda-daptomycin-label |
| `daptomycin-pneumonia` | stewardship, not-indicated | Daptomycin active with pneumonia (ICD-10 J12 to J18) on the problem list (Batch B R5) | fda-daptomycin-label, ats-idsa-cap-2019 |
| `drug-interaction` | ade, drug-interaction | Both drugs of a row in the knowledge base's interaction table are active; names the restricted drug and gives the label's advice. Rows so far: nirmatrelvir-ritonavir with simvastatin, lovastatin, atorvastatin, apixaban, rivaroxaban, tacrolimus, cyclosporine (Batch B R8); warfarin with trimethoprim-sulfamethoxazole, fluconazole, metronidazole (R6: monitor INR when starting and stopping; consider an empiric dose reduction, no percentage) | the labels in the row |
| `linezolid-serotonergic` | ade, drug-interaction | Linezolid active with one or more serotonergic drugs (SSRIs, SNRIs, tricyclics, buspirone, triptans, and tramadol, fentanyl, methadone, meperidine), all named (Batch B R3) | fda-linezolid-label |
| `fluoroquinolone-qtc` | ade, qt-prolongation | Levofloxacin or ciprofloxacin active and the latest QTc (LOINC 8636-3) above 500 ms, or 60 ms or more above an earlier QTc (Batch B R7) | the drug's label, aha-torsade-2010 |
| `pregnancy-bacteriuria` | stewardship, untreated-bacteriuria (or gbs-bacteriuria) | Pregnancy on the problem list (ICD-10 Z33.1, Z34, Z3A, O09, O21, O23) and a final urine isolate at 100,000 CFU/mL or more that no active agent covers (tested susceptible, or for group B streptococcus a beta-lactam the knowledge base presumes active); names the organism. Group B streptococcus below the threshold gives a note for intrapartum prophylaxis (Batch B R9) | idsa-asb-2019; cdc-gbs-2010 for group B streptococcus |
| `mrsa-pcr-negative` | stewardship, de-escalation | Vancomycin or linezolid active with pneumonia (ICD-10 J12 to J18) on the problem list, the latest MRSA nasal PCR (LOINC 90001-9) not detected 24 hours or more before, and no *S. aureus* in any culture (Batch B R10; pneumonia only) | ats-idsa-cap-2019, idsa-shea-asp-2016 |
| `narrow-to-culture` | stewardship, de-escalation | Cefepime, piperacillin-tazobactam, meropenem or ertapenem active 48 hours or more after the last final isolate, when every isolate tests susceptible to a narrower agent: ampicillin, then cefazolin (systemic breakpoint, not the urinary surrogate), then ceftriaxone (not for moderate-risk AmpC organisms). Silent with a source that needs anaerobic coverage, neutropenia or meningitis on the problem list (Batch B R11) | idsa-shea-asp-2016, clsi-m100 |
| `vancomycin-no-mrsa` | stewardship, de-escalation | Vancomycin on day 4 or later with at least one culture, every culture final, and every isolate gram-negative or no growth; silent with a detected MRSA nasal PCR or when `mrsa-pcr-negative` applies (Batch B R12) | idsa-shea-asp-2016 |

An oral option is the same drug when it is bioequivalent by mouth (levofloxacin, ciprofloxacin, metronidazole,
trimethoprim-sulfamethoxazole); otherwise an oral agent every final isolate tests susceptible to. The cefazolin
urinary surrogate counts only for urine isolates, and nitrofurantoin is never offered as a step-down. IV to PO is
not offered for meningitis or *S. aureus* bacteremia.

## Known limits (version 0.8.0)

- **Oral intake is not charted** in a structured form, in the cases or in OpenEMR. Owner decision, 2026-11-09: the
  IV to PO rule does not read it, and the finding asks the pharmacist to confirm intake before switching.
- **Listeria risk factors are read from problem codes only** (knowledge `listeria_risk_factors`, owner decision
  2026-11-12): organ or stem cell transplant, long-term immunosuppressive therapy including systemic steroids, HIV
  disease, diabetes, cancer (not non-melanoma skin cancer) and immunodeficiency, the groups ESCMID 2016 names. The
  rule sees no doses (no meningitis guideline sets a steroid threshold), CD4 counts or cancer activity, and does not
  read a problem's end date. WHO-only factors (pregnancy, end-stage kidney disease, cirrhosis, alcohol use disorder)
  are not triggers.
- **The cephalosporin backbone is not judged.** IDSA 2004, ESCMID 2016, WHO 2025 and NICE 2024 keep ceftriaxone or
  cefotaxime with ampicillin for immunocompromised adults; cefepime or meropenem appears only in review tables, so
  the rules do not flag ceftriaxone (owner decision, 2026-11-12).
- **Problems are matched by ICD-10 code.** Stock OpenEMR 8.4.1 returns problem-list conditions as text only;
  `clinical/spike/patches/0002-problem-list-condition-codes.diff` fixes that, and the OpenEMR image carries it.
  Without it the meningitis and duration rules stay silent (tested).
- **Prescription dates.** OpenEMR returns no start date unless the order's `date_added` is set (the loader sets it
  to the start date) and marks any order with an end date `completed`, so a future stop date reads as stopped.
  A dosage timing `boundsPeriod`, when an EHR sends one, is used instead.
- **Severity and source control are not judged.** IDSA 2026 allows completing an empirically started ceftriaxone course for a moderate-risk AmpC organism in a non-severe infection with clinical improvement and source control, but does not define non-severe. The AmpC and IV to PO findings state that condition and leave the judgment to the pharmacist (owner decision, 2026-11-12).
- **Pneumonia severity is not judged.** The duration review for pneumonia follows ATS 2025 (fewer than 5 days, at least 3, once stable in nonsevere CAP; 5 or more in severe CAP): it fires from day 5 without a stop date and states both, leaving severity to the pharmacist (owner decision, 2026-11-12). It does not check the groups the duration trials excluded (S. aureus, P. aeruginosa, empyema, necrotizing pneumonia), which reviews say need longer courses; ATS 2025's own text on them is not yet read.
- **Listeria age threshold.** The rule fires above 50 (IDSA 2004, ESCMID 2016) and cites WHO 2025 above 60, its own threshold, or for a risk factor WHO also lists. IDSA 2004 is cited only for the age criterion: its empiric table has no immunocompromised row.
- **Oral cephalosporins in urinary infection.** CLSI's cefazolin urinary surrogate is for uncomplicated UTI only, and no condition in the knowledge base is an uncomplicated UTI yet, so it is never offered. For pyelonephritis the IV to PO rule offers an oral third-generation cephalosporin only when the patient is on ceftriaxone, the isolate is ceftriaxone susceptible and it is not a moderate-risk AmpC organism (IDSA 2025 cUTI, IDSA 2026).
- **Reasons are fixed lines, not model output.** Each finding's data ends with a reviewed "Why it matters" line from the knowledge base (`why`), which the model restates; `try_explanations.py` reports whether each explanation keeps the line's key term. Criteria the model must not compare (such as the Listeria criteria) go in the summary, not the data: given as data, the model once wrote that a 67-year-old "does not meet" an over-50 criterion.
- **Fever, not severity, gates the AmpC exception.** With a temperature of 100.4 F or more in the last 24 hours (the IV to PO threshold and window), the bacteremia finding says the empiric-course exception does not apply yet; without fever it states the exception, since IDSA 2026 does not exclude bacteremia.
- **Coded lab results.** A result with a SNOMED CT answer (the MRSA nasal PCR: 260415000 not detected, 260373001
  detected) is sent by the loader as HL7 CWE and comes back from OpenEMR as valueString "<code> (<text>)", like an
  organism; the snapshot keeps it as a coded result. Urine colony counts come back as valueString "> 100000".
- **Bacteriuria in pregnancy is judged on one culture.** IDSA 2019 defines asymptomatic bacteriuria in women by two
  consecutive specimens; the rule fires on one at 100,000 CFU/mL or more (owner decision, 2026-11-30), and stays
  silent without a colony count.
- **Vancomycin's day count uses order dates.** Orders carry a start date, not a time, so "past 72 hours" is day 4 by
  calendar date.
- **Organisms are matched by SNOMED CT code.** A culture reported by name only matches no organism rule. Klebsiella aerogenes (62592009) is one concept that also carries its former name, Enterobacter aerogenes.
- The knowledge base holds what the 26 cases need and the closest related agents. An agent, organism or test it does
  not know is ignored, never guessed.
