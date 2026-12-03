import unittest
from unittest.mock import patch, MagicMock

from src.query.engine import QueryEngine
from src.query.llm_chain import DotaLLM, is_valid_key


class TestEngineAndLLM(unittest.TestCase):
    def test_api_key_validation(self):
        self.assertFalse(is_valid_key(None))
        self.assertFalse(is_valid_key(""))
        self.assertFalse(is_valid_key("   "))
        self.assertFalse(is_valid_key("your_gemini_api_key_here"))
        self.assertFalse(is_valid_key("optional_opendota_key"))
        self.assertTrue(is_valid_key("gsk_actualGroqKey123"))
        self.assertTrue(is_valid_key("sk-or-v1-actualOpenRouterKey456"))

    def test_dota_llm_without_key(self):
        llm = DotaLLM(load_defaults=False)
        self.assertFalse(llm.is_available)
        resp = llm.ask("Question", "Context data")
        self.assertIn("No valid LLM API key configured", resp)
        self.assertIn("Context data", resp)

    @patch("src.query.llm_chain.httpx.Client")
    def test_dota_llm_with_mocked_groq(self, mock_client_cls):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "choices": [{"message": {"content": "Axe's Culling Blade deals pure damage."}}]
        }
        mock_client = MagicMock()
        mock_client.post.return_value = mock_resp
        mock_client_cls.return_value.__enter__.return_value = mock_client

        llm = DotaLLM(groq_api_key="gsk_test123", openrouter_api_key=None)
        answer = llm.ask("What does Axe Culling Blade do?", "Axe Culling Blade context")
        self.assertEqual(answer, "Axe's Culling Blade deals pure damage.")

    @patch("src.query.llm_chain.httpx.Client")
    def test_dota_llm_fallback_to_openrouter(self, mock_client_cls):
        # Groq fails, OpenRouter succeeds
        mock_groq_resp = MagicMock()
        mock_groq_resp.raise_for_status.side_effect = Exception("Groq rate limit")

        mock_or_resp = MagicMock()
        mock_or_resp.status_code = 200
        mock_or_resp.raise_for_status.return_value = None
        mock_or_resp.json.return_value = {
            "choices": [{"message": {"content": "OpenRouter fallback response"}}]
        }

        mock_client = MagicMock()
        # First call is Groq (fails), second call is OpenRouter (succeeds)
        mock_client.post.side_effect = [Exception("Groq error"), Exception("Groq error 2"), Exception("Groq error 3"), mock_or_resp]
        mock_client_cls.return_value.__enter__.return_value = mock_client

        llm = DotaLLM(groq_api_key="gsk_test123", openrouter_api_key="sk-or-test456")
        answer = llm.ask("Question", "Context")
        self.assertEqual(answer, "OpenRouter fallback response")

    def test_query_engine_initialization(self):
        engine = QueryEngine()
        stats = engine.get_stats()
        self.assertIn("heroes", stats)
        self.assertIn("current_patch", stats)
        self.assertGreater(stats["heroes"], 0)
        self.assertTrue(engine.is_ready())
        self.assertIn("Groq", engine.active_provider)


if __name__ == "__main__":
    unittest.main()
