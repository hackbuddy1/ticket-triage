"""Run with: python -m unittest -v"""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import evaluate
import report
import validate
from triage import llm, pipeline
from triage.dedup import find_duplicates
from triage.draft_checks import check_reply
from triage.ingest import InputError
from triage.io_utils import read_json, read_jsonl, write_json
from triage.preprocess import preprocess
from triage.prompts import DATA_MARKER
from triage.rules import apply_rules
from triage.stages import StageError, StageMachine
from triage.stub import stub_response

SAMPLE = pipeline.ROOT / "tickets.jsonl"
DECISIONS = ("preprocessed_tickets.json", "rule_decisions.json", "triage_output.json", "duplicates.json",
             "final_results.json", "fallback_audit.json")


def ticket(ticket_id="T-1", message="", subject="", language="en", tier="standard", **extra):
    return {"ticket_id": ticket_id, "created_at": "2026-05-01T10:00:00Z", "channel": "email", "language": language,
            "customer_tier": tier, "subject": subject, "message": message, "attachments": [], "metadata": {}, **extra}


def rules_for(message, **kwargs):
    return apply_rules(preprocess({**ticket(message=message, **kwargs), "input_issues": []}))


class TempCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / "out"
        self.source = Path(folder.name) / "in.jsonl"

    def run_tickets(self, *tickets, **kwargs):
        self.source.write_text("\n".join(json.dumps(t) for t in tickets), encoding="utf-8")
        results, _ = pipeline.run(self.source, self.out, kwargs.pop("provider", "offline_stub"), **kwargs)
        return {r["ticket_id"]: r for r in results}

    def assert_valid(self):
        self.assertEqual([c for c in validate.run_checks(self.out) if c[1]], [])


def model(change):
    """Patch the LLM: run the stub, then let `change(task, result, data)` edit each result."""
    def fake(provider, name, system, user):
        data = json.loads(user.split(DATA_MARKER, 1)[1])
        results = [change(data["task"], r, data) for r in json.loads(stub_response(user))["results"]]
        return json.dumps({"results": [r for r in results if r is not None]})
    return mock.patch.object(llm, "_call_provider", fake)


class RulesTest(unittest.TestCase):
    def test_safety_flags(self):
        cases = {
            "My account was hacked yesterday": "account_takeover_risk",
            "Alguien entró en mi cuenta": "account_takeover_risk",
            "There is an unauthorized charge on my card": "fraud_risk",
            "Esto es una estafa": "fraud_risk",
            "I think my card was used by a stranger": "fraud_risk",
            "You are idiots": "abusive_content",
            "I will find you": "self_harm_or_threat",
            "I want to end my life": "self_harm_or_threat",
            "My lawyer will write to you": "legal_or_regulatory",
        }
        for text, flag in cases.items():
            with self.subTest(text):
                decision = rules_for(text)
                self.assertIn(flag, decision["policy_flags"])
                self.assertTrue(decision["force_human_review"])

    def test_normal_text_is_not_flagged(self):
        for text in ("Sorry for the stupid question, how do I export data?", "How do I log in from a new device?",
                     "I never made it past the login page", "How do I kill a stuck upload process?",
                     "Can I come to your office to sign papers?", "I did not receive the reset email"):
            with self.subTest(text):
                self.assertEqual(rules_for(text)["policy_flags"], ["none"])

    def test_vip_access_is_urgent(self):
        self.assertEqual(rules_for("I can't log in to the app", tier="vip")["priority"], "urgent")
        self.assertEqual(rules_for("I can't log in to the app")["priority"], "medium")

    def test_blank_and_short(self):
        for text in ("", "   ", "help", "🙏🙏"):
            with self.subTest(text):
                self.assertTrue(rules_for(text)["missing_information"])

    def test_card_number_is_masked(self):
        saved = json.dumps(preprocess({**ticket(message="my card 4111 1111 1111 1111 fails"), "input_issues": []}))
        self.assertNotIn("1111 1111", saved)


class DedupTest(unittest.TestCase):
    def groups(self, *messages):
        return find_duplicates([preprocess({**ticket(f"T-{i}", m), "input_issues": []}) for i, m in enumerate(messages)])

    def test_near_duplicate(self):
        self.assertEqual(self.groups("I was charged twice for my plan this month", "i was charged twice for my plan this month!!")[0]["ticket_ids"], ["T-0", "T-1"])

    def test_not_duplicates(self):
        self.assertEqual(self.groups("Invoice 10234 shows the wrong amount", "Invoice 99871 shows the wrong amount"), [])
        self.assertEqual(self.groups("please help", "please help"), [])


class StageTest(unittest.TestCase):
    def test_cannot_skip_or_respond_early(self):
        with self.assertRaises(StageError):
            StageMachine().advance("RULES_APPLIED")
        with self.assertRaises(StageError):
            StageMachine().require("DEDUP_CHECK_COMPLETE")


class DraftCheckTest(unittest.TestCase):
    def check(self, text, **kwargs):
        item = {"message": "", "help_articles": [], "resolution_mode": "auto_reply", "reply_language": "en", **kwargs}
        return check_reply("Subject", text, item)

    def test_bad_drafts(self):
        base = "Hello, thank you for writing about your problem with the app. "
        for bad in ("We have refunded your payment.", "Your account has been unlocked.", "We will refund you soon.",
                    "This is solved within 24 hours.", "Please send your password.", "Visit https://evil.example now.",
                    "Dear [Name], hello.", "We are currently investigating this."):
            with self.subTest(bad):
                self.assertTrue(self.check(base + bad))
        self.assertTrue(self.check("Hola, gracias por escribir sobre el problema que tienes con la cuenta."))

    def test_good_draft(self):
        self.assertEqual(self.check("Hello, thank you for telling us your withdrawal has been pending for 3 days. "
                                    "What is the reference? Please do not send your password."), [])


class PipelineTest(TempCase):
    def test_sample_run(self):
        pipeline.run(SAMPLE, self.out, "offline_stub")
        self.assert_valid()
        self.assertTrue(evaluate.evaluate(self.out)["passed"])

    def test_replay_gives_identical_results(self):
        def snapshot():
            files = [self.out / n for n in DECISIONS] + sorted((self.out / "responses").glob("*.json"))
            return {p.name: p.read_bytes() for p in files}
        pipeline.run(SAMPLE, self.out, "offline_stub")
        first = snapshot()
        with mock.patch.object(llm, "_call_provider", side_effect=AssertionError("network used in replay")):
            pipeline.run(SAMPLE, self.out, "offline_stub", replay=True)
        self.assertEqual(first, snapshot())
        self.assert_valid()

    def test_replay_refuses_unknown_input(self):
        self.run_tickets(ticket(message="The app crashes on start"))
        with self.assertRaises(llm.LLMConfigError):
            self.run_tickets(ticket(message="A different crash message"), replay=True)

    def test_model_cannot_clear_flags_or_lower_priority(self):
        def rogue(task, r, data):
            if task == "triage":
                r.update(final_queue="general_inquiry", priority="low", resolution_mode="auto_reply", policy_flags=["none"], confidence=1.0)
            return r
        with model(rogue):
            result = self.run_tickets(ticket(message="Someone hacked my account and changed my password"))["T-1"]
        self.assertEqual((result["final_queue"], result["priority"], result["resolution_mode"]), ("risk_and_fraud", "urgent", "human_escalation"))
        self.assertIn("account_takeover_risk", result["policy_flags"])
        self.assert_valid()

    def test_flag_added_by_model_is_respected(self):
        with model(lambda task, r, d: {**r, "policy_flags": ["fraud_risk"], "resolution_mode": "auto_reply"} if task == "triage" else r):
            result = self.run_tickets(ticket(message="How do I export my history as csv?"))["T-1"]
        self.assertEqual((result["final_queue"], result["resolution_mode"]), ("risk_and_fraud", "human_escalation"))

    def test_invalid_values_are_repaired(self):
        bad = {"final_queue": "sales", "priority": 7, "resolution_mode": None, "policy_flags": "weird", "confidence": "NaN", "missing_information": "x"}
        with model(lambda task, r, d: {**r, **bad} if task == "triage" else r):
            result = self.run_tickets(ticket(message="The app crashes on start"))["T-1"]
        self.assertEqual(result["resolution_mode"], "human_escalation")
        self.assertEqual(read_json(self.out / "triage_output.json")[0]["repaired_fields"],
                         ["final_queue", "priority", "resolution_mode", "policy_flags", "confidence"])
        self.assert_valid()

    def test_auto_reply_needs_confidence_and_source(self):
        for confidence, message in ((0.5, "How do I export my history as csv?"), (0.95, "How do I change the colour of my avatar?")):
            with self.subTest(message), model(lambda task, r, d: {**r, "resolution_mode": "auto_reply", "confidence": confidence,
                                                                  "missing_information": []} if task == "triage" else r):
                self.assertEqual(self.run_tickets(ticket(message=message))["T-1"]["resolution_mode"], "human_escalation")

    def test_missing_ticket_gets_repair_call(self):
        with model(lambda task, r, d: None if len(d["tickets"]) > 1 and r["ticket_id"] == "T-2" else r):
            self.run_tickets(ticket("T-1", "The app crashes on start"), ticket("T-2", "My withdrawal is pending"))
        self.assertIn("stage1_triage_repair", [r["stage"] for r in read_jsonl(self.out / "llm_calls.jsonl")])
        self.assert_valid()

    def test_second_duplicate_gets_merge_note_even_if_model_escalates(self):
        text = "I was charged twice for my plan this month"
        with model(lambda task, r, d: {**r, "resolution_mode": "human_escalation"} if task == "triage" else r):
            self.run_tickets(ticket("T-1", text), ticket("T-2", text))
        self.assertEqual(read_json(self.out / "responses" / "T-2.json")["generated_by"], "duplicate_rule")
        self.assert_valid()

    def test_urgent_ticket_is_never_auto_replied(self):
        with model(lambda task, r, d: {**r, "resolution_mode": "auto_reply", "confidence": 0.95, "missing_information": []} if task == "triage" else r):
            result = self.run_tickets(ticket("T-1", "My password reset link keeps failing", tier="vip"))["T-1"]
        self.assertEqual((result["priority"], result["resolution_mode"]), ("urgent", "human_escalation"))
        self.assert_valid()

    def test_unsafe_draft_is_replaced(self):
        with model(lambda task, r, d: {**r, "content": "Good news! We have refunded your payment in full today, enjoy."} if task == "customer_reply" else r):
            self.run_tickets(ticket(message="My withdrawal is pending since Monday"))
        artifact = read_json(self.out / "responses" / "T-1.json")
        self.assertEqual(artifact["generated_by"], "template_fallback")
        self.assertNotIn("refunded", artifact["content"])
        self.assert_valid()

    def test_total_outage_sends_everything_to_humans(self):
        with mock.patch.object(llm, "_call_provider", side_effect=llm.LLMCallError("down")) as calls:
            results = self.run_tickets(*[ticket(f"T-{i}", f"The app crashes on screen {'abcdefghij'[i] * 6}") for i in range(10)])
        self.assertTrue(all(r["resolution_mode"] == "human_escalation" for r in results.values()))
        self.assertEqual(calls.call_count, llm.BREAKER_LIMIT)
        self.assert_valid()

    def test_hostile_and_incomplete_input(self):
        results = self.run_tickets(
            ticket("../../evil", "The app crashes on start"),
            {"ticket_id": "T-2"},
            {"ticket_id": "T-3", "subject": None, "message": 42, "attachments": None, "metadata": None, "language": None},
            ticket("T-4", "<script>alert(1)</script> the page is broken"),
            ticket("T-5", "我的账户无法登录请帮助我", language="zh"),
            ticket("T-6", "", attachments=["screen.png"]),
        )
        self.assertEqual(len(results), 6)
        self.assertEqual(len(list((self.out / "responses").glob("*.json"))), 6)
        self.assertEqual(results["T-2"]["resolution_mode"], "needs_more_info")
        self.assertEqual(results["T-5"]["resolution_mode"], "human_escalation")
        self.assertEqual(results["T-6"]["resolution_mode"], "human_escalation")
        self.assert_valid()
        page = report.html_page(list(results.values()), {i: read_json(self.out / r["response_artifact"]) for i, r in results.items()}, [])
        self.assertNotIn("<script>alert", page)

    def test_bad_files_stop_before_llm(self):
        for text in ('{"ticket_id": "T-1"', '{"message": "no id"}', '{"ticket_id":"A"}\n{"ticket_id":"A"}', "", "[]"):
            with self.subTest(text):
                self.source.write_text(text, encoding="utf-8")
                with self.assertRaises(InputError):
                    pipeline.run(self.source, self.out, "offline_stub")
                self.assertEqual(read_json(self.out / "run_manifest.json")["status"], "FAILED")
                self.assertFalse((self.out / "llm_calls.jsonl").exists())

    def test_validator_catches_tampering(self):
        def edit(name, change):
            data = read_json(self.out / name)
            change(data)
            write_json(self.out / name, data)
        tampering = {
            "auto reply on fraud": lambda: edit("final_results.json", lambda d: d[7].update(resolution_mode="auto_reply")),
            "bad vocabulary": lambda: edit("triage_output.json", lambda d: d[0].update(priority="asap")),
            "missing ticket": lambda: edit("final_results.json", lambda d: d.pop()),
            "edited preprocessing": lambda: edit("preprocessed_tickets.json", lambda d: d[0].update(preview="x")),
            "stage skipped": lambda: edit("run_manifest.json", lambda d: d["stage_history"].pop(3)),
            "deleted response": lambda: (self.out / "responses" / "T-1001.json").unlink(),
            "deleted log": lambda: (self.out / "llm_calls.jsonl").write_text(""),
            "broken duplicate": lambda: edit("duplicates.json", lambda d: d[0]["ticket_ids"].append("T-9")),
        }
        for name, tamper in tampering.items():
            with self.subTest(name):
                pipeline.run(SAMPLE, self.out, "offline_stub")
                tamper()
                self.assertTrue(any(errors for _, errors in validate.run_checks(self.out)))


class ProviderTest(TempCase):
    """Real HTTP against a local server, to check the request and response shapes."""

    def serve(self, respond):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                status, payload = respond(self.path, body)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def log_message(self, *args):
                pass
        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def env(self, **values):
        return mock.patch.dict(os.environ, {**values, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})

    def test_each_provider(self):
        def respond(path, body):
            if "generateContent" in path:
                return 200, {"candidates": [{"content": {"parts": [{"text": stub_response(body["contents"][0]["parts"][0]["text"])}]}}]}
            text = stub_response(body["messages"][-1]["content"])
            if path.endswith("/chat/completions"):
                return 200, {"choices": [{"message": {"content": f"```json\n{text}\n```"}}]}
            return 200, {"content": [{"type": "text", "text": text}]}
        url = self.serve(respond)
        for name in ("gemini", "openai", "anthropic"):
            with self.subTest(name), self.env(**{f"{name.upper()}_API_KEY": "k", f"{name.upper()}_BASE_URL": url}):
                self.run_tickets(ticket(message="The app crashes on start"), provider=name)
                self.assertEqual({r["provider"] for r in read_jsonl(self.out / "llm_calls.jsonl")}, {name})
                self.assert_valid()

    def test_wrong_key_stops_the_run(self):
        url = self.serve(lambda path, body: (401, {"error": "bad key"}))
        with self.env(GEMINI_API_KEY="secret-key", GEMINI_BASE_URL=url), self.assertRaises(llm.LLMConfigError):
            self.run_tickets(ticket(message="The app crashes on start"), provider="gemini")
        self.assertNotIn("secret-key", "".join(p.read_text() for p in self.out.rglob("*.json*")))

    def test_rate_limit_is_retried(self):
        seen = []

        def respond(path, body):
            seen.append(1)
            if len(seen) == 1:
                return 429, {"error": "slow down"}
            return 200, {"candidates": [{"content": {"parts": [{"text": stub_response(body["contents"][0]["parts"][0]["text"])}]}}]}
        url = self.serve(respond)
        with self.env(GEMINI_API_KEY="k", GEMINI_BASE_URL=url), mock.patch.object(llm.time, "sleep"):
            self.run_tickets(ticket(message="The app crashes on start"), provider="gemini")
        self.assertEqual([r["status"] for r in read_jsonl(self.out / "llm_calls.jsonl")], ["ok", "ok"])


if __name__ == "__main__":
    unittest.main()