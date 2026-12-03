import unittest
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from src.interfaces.api import create_app
from src.query.retriever import RetrievalResult


class TestPhase5FastAPIBackend(unittest.TestCase):
    def _make_mock_engine(self):
        engine = MagicMock()
        engine.active_provider = "Groq"
        engine.is_ready.return_value = True
        engine.last_trace = ["normalize: intent=interaction", "synthesize: provider=Groq"]
        engine.get_stats.return_value = {
            "heroes": 127,
            "items": 501,
            "abilities": 789,
            "patch_notes": 7830,
            "aliases": 144,
            "current_patch": "7.41",
            "backend": "supabase",
        }
        engine.query_with_details.return_value = (
            "Shallow Grave prevents lethal damage from Culling Blade. (Patch 7.41)",
            "## Current Patch: 7.41",
            RetrievalResult(
                current_patch="7.41",
                confidence="high",
                graph_facts=["Interaction [Culling Blade <-> Shallow Grave] (does_not_kill)"],
            ),
        )
        return engine

    def test_health_and_status(self):
        app = create_app(engine=self._make_mock_engine(), access_key="secret123", rate_limit_per_min=10)
        client = TestClient(app)

        r_health = client.get("/health")
        self.assertEqual(r_health.status_code, 200)
        self.assertEqual(r_health.json()["status"], "ok")

        r_status = client.get("/status")
        self.assertEqual(r_status.status_code, 200)
        self.assertEqual(r_status.json()["current_patch"], "7.41")
        self.assertEqual(r_status.json()["backend"], "supabase")
        self.assertTrue(r_status.json()["ready"])

    def test_chat_requires_key_and_returns_graph_facts(self):
        engine = self._make_mock_engine()
        app = create_app(engine=engine, access_key="secret123", rate_limit_per_min=10)
        client = TestClient(app)

        # Missing key -> 401
        r_unauth = client.post("/chat", json={"question": "Axe vs Dazzle"})
        self.assertEqual(r_unauth.status_code, 401)

        # Valid key -> 200
        r_ok = client.post(
            "/chat",
            json={"question": "What happens when axe ults dazzle on grave?"},
            headers={"X-API-Key": "secret123"},
        )
        self.assertEqual(r_ok.status_code, 200)
        body = r_ok.json()
        self.assertIn("Shallow Grave", body["answer"])
        self.assertEqual(body["current_patch"], "7.41")
        self.assertEqual(len(body["graph_facts"]), 1)
        self.assertEqual(len(body["trace"]), 2)

    def test_rate_limit_and_feedback(self):
        engine = self._make_mock_engine()
        app = create_app(engine=engine, access_key="", rate_limit_per_min=2)
        client = TestClient(app)

        self.assertEqual(client.post("/chat", json={"question": "q1"}).status_code, 200)
        self.assertEqual(client.post("/feedback", json={"question": "q1", "answer": "a1", "rating": 1}).status_code, 200)
        engine.save_feedback.assert_called_once()

        # 3rd request within 1 minute hits rate limit
        r_limited = client.post("/chat", json={"question": "q2"})
        self.assertEqual(r_limited.status_code, 429)

    def test_daily_quota_guard(self):
        engine = self._make_mock_engine()
        app = create_app(engine=engine, access_key="", rate_limit_per_min=50, daily_query_limit=2)
        client = TestClient(app)

        self.assertEqual(client.post("/chat", json={"question": "q1"}).status_code, 200)
        self.assertEqual(client.post("/chat", json={"question": "q2"}).status_code, 200)
        r_cap = client.post("/chat", json={"question": "q3"})
        self.assertEqual(r_cap.status_code, 429)
        self.assertIn("daily quota", r_cap.json()["detail"].lower())
        self.assertEqual(client.get("/status").json()["daily_requests_used"], 2)


if __name__ == "__main__":
    unittest.main()
