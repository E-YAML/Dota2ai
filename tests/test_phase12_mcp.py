import unittest
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from src.interfaces.api import create_app
from src.query.retriever import RetrievalResult


class TestPhase12MCPServer(unittest.TestCase):
    def test_mcp_initialize_list_and_call_tools(self):
        mock_engine = MagicMock()
        mock_engine.active_provider = "Groq"
        mock_engine.is_ready.return_value = True
        mock_engine.get_stats.return_value = {"current_patch": "7.42a"}
        mock_engine.query_with_details.return_value = (
            "Hero Facets have been removed.",
            "ctx",
            RetrievalResult(current_patch="7.42a", confidence="high"),
        )

        app = create_app(engine=mock_engine, access_key="", rate_limit_per_min=50)
        client = TestClient(app)

        # 1. initialize
        r_init = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(r_init.status_code, 200)
        self.assertEqual(r_init.json()["result"]["serverInfo"]["name"], "dota2ai-mcp")

        # 2. tools/list
        r_list = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = [t["name"] for t in r_list.json()["result"]["tools"]]
        self.assertIn("ask_dota_assistant", tool_names)
        self.assertIn("analyze_match", tool_names)
        self.assertIn("calculate_dota_math", tool_names)

        # 3. tools/call -> ask_dota_assistant
        r_ask = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "ask_dota_assistant", "arguments": {"question": "Are facets in Dota 2?"}},
            },
        )
        self.assertEqual(r_ask.status_code, 200)
        self.assertIn("Hero Facets have been removed", r_ask.json()["result"]["content"][0]["text"])

        # 4. tools/call -> calculate_dota_math
        r_calc = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "calculate_dota_math", "arguments": {"question": "buyback cost at 13000 net worth"}},
            },
        )
        self.assertIn("1,200 gold", r_calc.json()["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
