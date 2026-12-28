"""The explanation step's contract: the model sees only the finding, a pinned model (by digest on Ollama; by file,
alias and build on llama-server), and a guard that withholds
any explanation carrying a number or an antimicrobial the finding does not hold. Standard library only, so it runs in
pre-commit:  python3 clinical/agent/test_explain.py"""
import json
import tempfile
import unittest
from pathlib import Path

from explain import DEFAULT_MODEL_FILE, Explainer, ModelUnavailable, check, message
from lvrules import Knowledge, evaluate, from_case

HERE = Path(__file__).resolve().parent
CITATIONS = json.loads((HERE.parent / "scenarios" / "citations.json").read_text())["citations"]
DIGEST = "ab" * 32
PINNED = json.loads(DEFAULT_MODEL_FILE.read_text())
FIRST_FILE = next(iter(PINNED["files"]))
# The Ollama pin as it was before changelog #228, so that server's path stays tested.
GEMMA = {"server": "ollama", "name": "gemma4:26b", "digest": f"sha256:{DIGEST}", "prompt": "prompts/explain-v2.txt",
         "options": {"temperature": 0, "seed": 7, "num_predict": 400}}


def as_dict(f):
    return {"rule": f.rule, "module": f.module, "type": f.type, "drug": f.drug, "summary": f.summary,
            "evidence": list(f.evidence),
            "citations": [{"ref": r, "title": CITATIONS.get(r, {}).get("title", r)} for r in f.refs]}


def every_finding():
    kb = Knowledge.load()
    for path in sorted((HERE.parent / "scenarios" / "cases").glob("*.json")):
        case = json.loads(path.read_text())
        for f in evaluate(from_case(case, kb), kb, set(case["modules"])):
            yield case["id"], as_dict(f)


class FakeModelServer:
    """Answers as Ollama (/api/tags, /api/chat) and as llama-server (/props, /v1/chat/completions)."""
    def __init__(self, reply="", models=None, props=None, fail=False):
        self.reply, self.fail, self.requests = reply, fail, []
        self.models = [{"name": "gemma4:26b", "digest": DIGEST}] if models is None else models
        self.props = {"model_alias": PINNED["name"], "model_path": f"/srv/models/{FIRST_FILE}",
                      "build_info": PINNED["build"]} if props is None else props

    def __call__(self, method, url, body):
        self.requests.append((method, url, body))
        if self.fail:
            raise OSError("connection refused")
        if url.endswith("/api/tags"):
            return {"models": self.models}
        if url.endswith("/props"):
            return self.props
        if url.endswith("/v1/chat/completions"):
            return {"choices": [{"message": {"role": "assistant", "content": self.reply}}]}
        return {"message": {"role": "assistant", "content": self.reply}}


def explainer(fake, **config):
    config = {**PINNED, **config} if config.get("server", "llama-server") == "llama-server" else config
    with tempfile.TemporaryDirectory() as tmp:
        model_file = Path(tmp) / "model.json"
        (Path(tmp) / "prompts").symlink_to(HERE / "prompts")
        model_file.write_text(json.dumps(config))
        return Explainer("http://model.test:8085/", model_file, call=fake)


class GuardTests(unittest.TestCase):
    def test_restating_any_real_finding_passes(self):
        for case, f in every_finding():
            with self.subTest(case=case, rule=f["rule"]):
                self.assertIsNone(check(f["summary"] + " " + " ".join(f["evidence"]), f))

    def test_a_number_the_finding_lacks_is_withheld(self):
        case, f = next(every_finding())
        self.assertIn("numbers", check(f"{f['summary']} Recheck in 72 hours.", f))

    def test_a_drug_the_finding_lacks_is_withheld_even_one_the_knowledge_base_does_not_list(self):
        case, f = next(every_finding())
        for drug in ("meropenem", "doxycycline", "Linezolid"):
            with self.subTest(drug=drug):
                self.assertIn("antimicrobials", check(f"{f['summary']} Consider {drug} instead.", f))

    def test_a_drug_class_is_not_a_drug(self):
        case, f = next(every_finding())
        self.assertIsNone(check(f"{f['summary']} This matters for cephalosporins and carbapenems.", f))

    def test_empty_or_overlong_replies_are_withheld(self):
        case, f = next(every_finding())
        self.assertIsNotNone(check("", f))
        self.assertIsNotNone(check("word " * 400, f))

    def test_the_model_is_told_the_finding_and_nothing_else(self):
        case, f = next(every_finding())
        text = message(f)
        self.assertIn(f["summary"], text)
        self.assertTrue(all(e in text for e in f["evidence"]))
        self.assertTrue(all(c["title"] in text for c in f["citations"]))


class ExplainerTests(unittest.TestCase):
    def setUp(self):
        self.case, self.finding = next(every_finding())

    def test_a_guarded_reply_is_returned_with_the_pinned_options(self):
        fake = FakeModelServer(reply=self.finding["summary"])
        self.assertEqual(explainer(fake).explain(self.finding), {"status": "ok", "text": self.finding["summary"], "cached": False})
        method, url, body = fake.requests[-1]
        self.assertEqual((method, url), ("POST", "http://model.test:8085/v1/chat/completions"))
        self.assertEqual((body["model"], body["stream"], body["chat_template_kwargs"]),
                         ("qwen4-35b-a3b", False, {"enable_thinking": False}))
        self.assertEqual({k: body[k] for k in ("temperature", "seed", "max_tokens")},
                         {"temperature": 0, "seed": 7, "max_tokens": 300})
        self.assertEqual(body["messages"][0]["content"], (HERE / "prompts" / "explain-v3.txt").read_text())

    def test_the_ollama_server_is_still_supported(self):
        fake = FakeModelServer(reply=self.finding["summary"])
        exp = explainer(fake, **GEMMA)
        exp.check_model()
        self.assertEqual(exp.explain(self.finding)["status"], "ok")
        method, url, body = fake.requests[-1]
        self.assertEqual((method, url), ("POST", "http://model.test:8085/api/chat"))
        self.assertEqual((body["model"], body["stream"], body["think"]), ("gemma4:26b", False, False))
        self.assertEqual(body["options"], {"temperature": 0, "seed": 7, "num_predict": 400})

    def test_an_unguarded_reply_is_withheld_not_repaired(self):
        reply = explainer(FakeModelServer(reply="Switch to doxycycline 100 mg.")).explain(self.finding)
        self.assertEqual(reply["status"], "withheld")
        self.assertNotIn("text", reply)

    def test_an_unreachable_model_leaves_the_finding_unexplained(self):
        self.assertEqual(explainer(FakeModelServer(fail=True)).explain(self.finding)["status"], "unavailable")
        for config in ({}, GEMMA):
            with self.assertRaises(ModelUnavailable):
                explainer(FakeModelServer(fail=True), **config).check_model()

    def test_llama_server_must_run_the_pinned_alias_file_and_build(self):
        good = FakeModelServer().props
        explainer(FakeModelServer()).check_model()
        for change, reason in (({"model_alias": "other"}, "does not have"),
                               ({"model_path": "/srv/models/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"}, "not the pinned"),
                               ({"build_info": "b14000-0000000"}, "not the pinned"),
                               ({"model_path": None}, "not the pinned")):
            with self.subTest(change=change), self.assertRaisesRegex(ModelUnavailable, reason):
                explainer(FakeModelServer(props={**good, **change})).check_model()

    def test_ollama_must_hold_the_pinned_digest(self):
        explainer(FakeModelServer(), **GEMMA).check_model()
        with self.assertRaisesRegex(ModelUnavailable, "not the pinned version"):
            explainer(FakeModelServer(models=[{"name": "gemma4:26b", "digest": "cd" * 32}]), **GEMMA).check_model()
        with self.assertRaisesRegex(ModelUnavailable, "does not have"):
            explainer(FakeModelServer(models=[]), **GEMMA).check_model()

    def test_a_model_file_without_a_real_pin_is_refused(self):
        for config in ({**GEMMA, "digest": "MODEL_DIGEST"}, {"files": {FIRST_FILE: "MODEL_DIGEST"}}, {"files": {}},
                       {"build": ""}, {"server": "vllm"}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                explainer(FakeModelServer(), **config)

    def test_the_pinned_files_and_build_are_part_of_the_cache_key(self):
        a, b = explainer(FakeModelServer()), explainer(FakeModelServer(), build="b14000-0000000")
        self.assertNotEqual(a.key(self.finding), b.key(self.finding))


if __name__ == "__main__":
    unittest.main()
