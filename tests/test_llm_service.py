import unittest
from unittest.mock import patch

import httpx
import openai

from services.llm_service import LLMError, SQLResponse, generate_sql


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", OPENAI_API_KEY="test", LLM_PROVIDER="openai"))
        self.enterContext(patch("services.llm_service.dotenv_values", return_value={}))
        self.factory = self.enterContext(patch("services.llm_service.openai.OpenAI"))
        self.parse = self.factory.return_value.__enter__.return_value.responses.parse
        self.parse.return_value.status = "completed"

    @patch.dict("os.environ", LLM_PROVIDER="gemini", GEMINI_API_KEY="google-test")
    def test_gemini(self):
        client = self.factory.return_value.__enter__.return_value
        choice = client.chat.completions.parse.return_value.choices[0]
        choice.finish_reason = "stop"
        choice.message.parsed = SQLResponse(sql="SELECT 1", explanation="Test", requires_clarification=False)
        self.assertEqual(generate_sql("Example").sql, "SELECT 1")
        self.assertEqual(self.factory.call_args.kwargs["api_key"], "google-test")
        self.assertIn("googleapis.com", self.factory.call_args.kwargs["base_url"])
        self.parse.assert_not_called()

    @patch.dict("os.environ", LLM_PROVIDER="gemini", GEMINI_API_KEY="")
    def test_no_paid_fallback(self):
        with self.assertRaisesRegex(LLMError, "GEMINI_API_KEY"):
            generate_sql("Example")
        self.factory.assert_not_called()

    def test_generation(self):
        result = SQLResponse.model_validate_json(
            '{"sql":"SELECT 1","explanation":"Example","requires_clarification":false}'
        )
        self.parse.return_value.output_parsed = result
        self.assertEqual(generate_sql("Example"), result)
        self.assertIs(self.parse.call_args.kwargs["text_format"], SQLResponse)
        self.assertEqual(self.factory.call_args.kwargs["max_retries"], 2)
        self.assertEqual(self.factory.call_args.kwargs["timeout"], 30)

    def test_clarification(self):
        result = SQLResponse(sql="", explanation="Which shift?", requires_clarification=True)
        self.parse.return_value.output_parsed = result
        self.assertTrue(generate_sql("Which one?").requires_clarification)
        self.parse.return_value.output_parsed = result.model_copy(update={"sql": "SELECT 1"})
        with self.assertRaises(LLMError):
            generate_sql("Which one?")

    def test_timeout(self):
        self.parse.side_effect = openai.APITimeoutError(request=httpx.Request("POST", "https://example.com"))
        with self.assertRaisesRegex(LLMError, "timed out"):
            generate_sql("How many machines?")

    def test_missing_or_incomplete(self):
        for status in ("completed", "incomplete"):
            self.parse.return_value.status = status
            self.parse.return_value.output_parsed = None
            with self.assertRaises(LLMError):
                generate_sql("How many machines?")
