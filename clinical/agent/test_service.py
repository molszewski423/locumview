"""The agent service's contract: findings for one patient's FHIR resources, with evidence and citations; refusals for
input it cannot read. Runs in the pinned Python image with the hash-pinned packages:  clinical/agent/run.sh test"""
import json
from pathlib import Path
import unittest

from fastapi.testclient import TestClient

from lvrules import Knowledge
from service import DEFAULT_CITATIONS, MAX_RESOURCES, create_app
from test_explain import PINNED, FakeModelServer, explainer

HERE = Path(__file__).resolve().parent
CITATIONS = json.loads(DEFAULT_CITATIONS.read_text())["citations"]


def fixture(name):
    return json.loads((HERE / "fixtures" / "fhir" / f"{name}.json").read_text())


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app(Knowledge.load(), CITATIONS, "America/New_York"))

    def post(self, body):
        return self.client.post("/v1/findings", json=body)

    def test_findings_carry_evidence_and_citations(self):
        reply = self.post({"resources": fixture("uti-esbl-mismatch-01")})
        self.assertEqual(reply.status_code, 200)
        body = reply.json()
        self.assertEqual(body["as_of"], "2026-10-22T09:40:00-04:00")
        (finding,) = body["findings"]
        self.assertEqual((finding["module"], finding["type"], finding["drug"]),
                         ("stewardship", "bug-drug-mismatch", "Ceftriaxone"))
        self.assertTrue(finding["evidence"])
        self.assertEqual({c["ref"] for c in finding["citations"]}, {"clsi-m100", "idsa-shea-asp-2016"})
        self.assertTrue(all(c["title"] != c["ref"] for c in finding["citations"]))

    def test_every_case_matches_its_expected_findings(self):
        for path in sorted((HERE.parent / "scenarios" / "cases").glob("*.json")):
            case = json.loads(path.read_text())
            reply = self.post({"resources": fixture(case["id"]), "modules": case["modules"]})
            got = sorted((f["module"], f["type"], f["drug"]) for f in reply.json()["findings"])
            with self.subTest(case=case["id"]):
                self.assertEqual(got, sorted((e["module"], e["type"], e["drug"]) for e in case["expected_findings"]))

    def test_modules_filter_the_findings(self):
        reply = self.post({"resources": fixture("cap-levofloxacin-ivpo-01"), "modules": ["stewardship"]})
        self.assertEqual(reply.json()["findings"], [])

    def test_unknown_module_is_refused(self):
        self.assertEqual(self.post({"resources": fixture("cap-levofloxacin-ivpo-01"), "modules": ["triage"]}).status_code,
                         422)

    def test_opioid_module_returns_the_benzodiazepine_finding(self):
        reply = self.post({"resources": fixture("opioid-lorazepam-postop-01"), "modules": ["opioid"]})
        (f,) = reply.json()["findings"]
        self.assertEqual((f["module"], f["type"], f["drug"]), ("opioid", "opioid-benzodiazepine", "Lorazepam"))

    def test_ade_module_returns_the_duplicate_anticoagulation_and_suspected_hit_findings(self):
        reply = self.post({"resources": fixture("anticoag-apixaban-heparin-duplicate-01"), "modules": ["ade"]})
        self.assertEqual(sorted((f["module"], f["type"], f["drug"]) for f in reply.json()["findings"]),
                         [("ade", "duplicate-anticoagulation", "Heparin"), ("ade", "suspected-hit", "Heparin")])

    def test_more_than_one_patient_is_refused(self):
        resources = fixture("cap-levofloxacin-ivpo-01")
        resources.append(dict(next(r for r in resources if r["resourceType"] == "Patient"), id="another"))
        self.assertEqual(self.post({"resources": resources}).status_code, 422)

    def test_a_chart_without_an_encounter_is_refused(self):
        resources = [r for r in fixture("cap-levofloxacin-ivpo-01") if r["resourceType"] != "Encounter"]
        self.assertEqual(self.post({"resources": resources}).status_code, 422)

    def test_an_unreadable_chart_is_refused_without_detail(self):
        resources = fixture("cap-levofloxacin-ivpo-01")
        for r in resources:
            if r["resourceType"] == "Patient":
                r["birthDate"] = "not a date"
        reply = self.post({"resources": resources})
        self.assertEqual(reply.status_code, 422)
        self.assertNotIn("not a date", reply.text)   # chart content is not echoed back

    def test_an_oversized_request_is_refused(self):
        resources = [{"resourceType": "Observation"}] * (MAX_RESOURCES + 1)
        self.assertEqual(self.post({"resources": resources}).status_code, 422)

    def test_an_unknown_time_zone_fails_at_start(self):
        with self.assertRaises(Exception):
            create_app(Knowledge.load(), CITATIONS, "Mars/Olympus_Mons")

    def test_health_reports_the_knowledge_version(self):
        self.assertEqual(self.client.get("/healthz").json(), {"status": "ok", "knowledge_version": "0.14.0"})

    def test_no_api_documentation_is_served(self):
        for path in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual(self.client.get(path).status_code, 404, path)


class ExplanationTests(unittest.TestCase):
    def test_a_reload_serves_the_explanation_from_memory(self):
        fake = FakeModelServer(reply="Levofloxacin is given IV while the patient is stable.")
        client = self.client(fake)
        first = client.post("/v1/explanations", json={"resources": fixture("cap-levofloxacin-ivpo-01"), "modules": ["iv-to-po"]}).json()
        calls = len(fake.requests)
        second = client.post("/v1/explanations", json={"resources": fixture("cap-levofloxacin-ivpo-01"), "modules": ["iv-to-po"]}).json()
        self.assertEqual(len(fake.requests), calls)              # no model call and no model-server check
        (a,), (b,) = first["explanations"], second["explanations"]
        self.assertEqual((a["cached"], b["cached"]), (False, True))
        self.assertEqual(a["text"], b["text"])

    def test_a_changed_finding_is_explained_again(self):
        fake = FakeModelServer(reply="Levofloxacin is given IV while the patient is stable.")
        client = self.client(fake)
        client.post("/v1/explanations", json={"resources": fixture("cap-levofloxacin-ivpo-01"), "modules": ["iv-to-po"]})
        chats = sum(u.endswith("/chat/completions") for _, u, _ in fake.requests)
        resources = fixture("pyelo-kaerogenes-ivpo-01")           # another patient: other findings, other data
        client.post("/v1/explanations", json={"resources": resources})
        self.assertGreater(sum(u.endswith("/chat/completions") for _, u, _ in fake.requests), chats)

    def test_an_unavailable_model_is_tried_again(self):
        fake = FakeModelServer(fail=True)
        exp = explainer(fake)
        finding = {"type": "t", "module": "m", "drug": "D", "summary": "s", "evidence": ["e"], "citations": []}
        self.assertEqual(exp.explain(finding)["status"], "unavailable")
        self.assertIsNone(exp.cached(finding))

    def client(self, fake):
        return TestClient(create_app(Knowledge.load(), CITATIONS, "America/New_York", explainer(fake) if fake else None))

    def test_each_of_the_services_own_findings_is_explained(self):
        fake = FakeModelServer(reply="Levofloxacin is given IV while the patient is stable.")
        reply = self.client(fake).post("/v1/explanations", json={"resources": fixture("cap-levofloxacin-ivpo-01"), "modules": ["iv-to-po"]})
        self.assertEqual(reply.status_code, 200)
        body = reply.json()
        self.assertEqual(body["model"], {"name": "qwen4-35b-a3b", "server": "llama-server", "files": PINNED["files"],
                                         "build": PINNED["build"], "prompt": "prompts/explain-v3.txt"})
        (e,) = body["explanations"]
        self.assertEqual((e["type"], e["drug"], e["status"]), ("iv-to-po-switch", "Levofloxacin", "ok"))
        chat = [b for m, u, b in fake.requests if u.endswith("/v1/chat/completions")]
        self.assertEqual(len(chat), 1)
        sent = json.dumps(chat[0])
        self.assertNotIn("birthDate", sent)          # the finding goes to the model, never the chart
        self.assertNotIn("LV-cap-levofloxacin", sent)

    def test_a_reply_that_adds_a_drug_is_withheld(self):
        fake = FakeModelServer(reply="Switch to doxycycline.")
        (e,) = self.client(fake).post("/v1/explanations",
                                      json={"resources": fixture("cap-levofloxacin-ivpo-01"), "modules": ["iv-to-po"]}).json()["explanations"]
        self.assertEqual(e["status"], "withheld")
        self.assertNotIn("text", e)

    def test_no_findings_no_model_call(self):
        fake = FakeModelServer(fail=True)
        reply = self.client(fake).post("/v1/explanations",
                                       json={"resources": fixture("cap-levofloxacin-ivpo-01"), "modules": ["stewardship"]})
        self.assertEqual(reply.json()["explanations"], [])
        self.assertEqual(fake.requests, [])

    def test_without_a_model_or_with_the_wrong_one_the_route_says_so(self):
        body = {"resources": fixture("cap-levofloxacin-ivpo-01")}
        self.assertEqual(self.client(None).post("/v1/explanations", json=body).status_code, 503)
        wrong = FakeModelServer(props={**FakeModelServer().props, "build_info": "b14000-0000000"})
        reply = self.client(wrong).post("/v1/explanations", json=body)
        self.assertEqual(reply.status_code, 503)
        self.assertEqual([u for m, u, b in wrong.requests if u.endswith("/chat/completions")], [])

    def test_the_same_refusals_as_findings(self):
        resources = [r for r in fixture("cap-levofloxacin-ivpo-01") if r["resourceType"] != "Encounter"]
        self.assertEqual(self.client(FakeModelServer()).post("/v1/explanations", json={"resources": resources}).status_code,
                         422)


if __name__ == "__main__":
    unittest.main()
