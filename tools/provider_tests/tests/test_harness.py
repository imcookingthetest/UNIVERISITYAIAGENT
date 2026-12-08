import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from uatest import metrics, simulate  # noqa: E402
from uatest.clients import parse_wit  # noqa: E402
from uatest.core import (ROOT, BudgetError, FreeGate, GateError, Ledger, NetworkBlocked,  # noqa: E402
                         load_config)

CF = "@cf/google/gemma-4-26b-a4b-it"


class GateTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.ledger = Ledger(Path(self.dir.name) / "l.sqlite")
        self.gate = FreeGate(load_config(), self.ledger)

    def tearDown(self):
        self.ledger.db.close()
        self.dir.cleanup()

    def test_groq_is_disabled_on_this_pc(self):
        with self.assertRaises(GateError):
            self.gate.check("groq", "whisper-large-v3", "stt")

    def test_unknown_provider_model_and_stage_are_denied(self):
        for args in (("openai", "gpt", "writing"), ("cloudflare", "@cf/other", "writing"),
                     ("cloudflare", CF, "stt")):
            with self.assertRaises(GateError):
                self.gate.check(*args)

    def test_unregistered_file_is_denied(self):
        with self.assertRaises(GateError):
            self.gate.check("cloudflare", CF, "vision", [ROOT / "README.md"])

    def test_neuron_budget_stops_calls(self):
        self.ledger.add(provider="cloudflare", model=CF, ok=1, neurons_est=7999)
        with self.assertRaises(BudgetError):
            self.gate.check("cloudflare", CF, "writing", tokens=2000, out_tokens=2000)

    def test_router_must_be_local(self):
        with self.assertRaises(GateError):
            self.gate.check_url("cloudflare", "https://api.cloudflare.com/x")
        with self.assertRaises(GateError):
            self.gate.check_url("wit", "https://api.wit.ai.example.com/dictation")

    def test_block_page_stops_the_provider(self):
        with self.assertRaises(NetworkBlocked):
            self.gate.inspect_response("cloudflare", "<title>Tenaris Secure Web Gateway</title>")
        with self.assertRaises(NetworkBlocked):
            self.gate.check("cloudflare", CF, "writing")


class MetricTests(unittest.TestCase):
    def test_wer(self):
        r = metrics.align("the gradient points up".split(), "the gradient point up now".split())
        self.assertEqual((r["sub"], r["del"], r["ins"]), (1, 0, 1))

    def test_numbers_are_normalised(self):
        self.assertEqual(metrics.normalize("Slide 12, x-axis"), ["slide", "twelve", "x", "axis"])

    def test_terms(self):
        r = metrics.term_recall(["standard error", "gradient"], "The standard error is small.")
        self.assertEqual(r["missing"], ["gradient"])

    def test_merge_removes_repeated_words(self):
        self.assertEqual(metrics.merge_overlap("we study the tangent plane", "the tangent plane and more"),
                         "we study the tangent plane and more")
        self.assertEqual(metrics.merge_overlap("a cut wor", "unrelated text"), "a cut wor unrelated text")

    def test_latex_and_notes(self):
        self.assertTrue(metrics.latex_balanced("$x^{2}$ and $$y$$"))
        self.assertFalse(metrics.latex_balanced("$x^{2$"))
        obj = {"operations": [{"content": "value 99", "sources": ["S009"]}]}
        c = metrics.check_notes(obj, {"S001"}, [["value"]], "no numbers here")
        self.assertEqual((c["unknown_sources"], c["numbers_not_in_source"]), (["S009"], ["99"]))

    def test_vision_score(self):
        answer = '{"text":"Gradient","formulas_latex":["x^{2} y + 3y"]}'
        r = metrics.score_vision(answer, [["gradient"], ["x^2y+3y"], ["hessian"]])
        self.assertEqual((r["found"], r["missing"]), (2, ["hessian"]))

    def test_wit_stream(self):
        body = '{"text":"a","type":"PARTIAL_TRANSCRIPTION"}\r\n{"text":"a b","is_final":true}\r\n{"text":"c","is_final":true}'
        self.assertEqual(parse_wit(body), ("a b c", None))


class SimulationTests(unittest.TestCase):
    def test_tuesday_overflow_and_blocked_scenario(self):
        a = simulate.Assumptions()
        normal = simulate.simulate(a, groq=True, weeks=1)
        self.assertTrue(all(r["audio_backlog_h"] == 0 for r in normal))
        blocked = simulate.simulate(a, groq=False, weeks=1)
        self.assertGreater(blocked[1]["audio_backlog_h"], 0)
        self.assertGreater(simulate.weekly_cf_need(a), 70000)


if __name__ == "__main__":
    unittest.main()
