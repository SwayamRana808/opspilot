from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

import httpx

from apps.llm.providers import (GeminiProvider, GroundedAnswer, InvalidProviderResponse, OpenAIProvider,
                                ProviderError, ProviderNotConfigured, ProviderUnavailable, get_provider)


class OpenAIAdapterTests(SimpleTestCase):
    def setUp(self):
        self.provider = OpenAIProvider(
            api_key="synthetic-test-key",
            base_url="https://provider.invalid/v1",
            embedding_model="text-embedding-3-small",
            chat_model="gpt-4.1-mini",
            dimensions=1536,
        )

    @patch("apps.llm.providers.httpx.post")
    def test_embeddings_are_dimension_validated_and_keep_input_order(self, post):
        post.return_value = type("Response", (), {
            "status_code": 200,
            "headers": {},
            "is_success": True,
            "json": lambda self: {"data": [
                {"index": 1, "embedding": [2.0] * 1536},
                {"index": 0, "embedding": [1.0] * 1536},
            ]},
        })()
        vectors = self.provider.embed(["first", "second"])
        self.assertEqual(vectors[0][0], 1.0)
        self.assertEqual(vectors[1][0], 2.0)
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["dimensions"], 1536)
        self.assertEqual(payload["model"], "text-embedding-3-small")

    @patch("apps.llm.providers.httpx.post")
    def test_structured_answer_uses_responses_api_and_pydantic_validation(self, post):
        structured = GroundedAnswer(answer="Reconcile the batch.", citation_chunk_ids=["chunk-123"], abstain=False)
        post.return_value = type("Response", (), {
            "status_code": 200,
            "headers": {},
            "is_success": True,
            "json": lambda self: {
                "output": [{"type": "message", "content": [{"type": "output_text", "text": structured.model_dump_json()}]}],
                "usage": {"input_tokens": 21, "output_tokens": 8},
            },
        })()
        result, input_tokens, output_tokens = self.provider.answer(
            "How?", [{"chunk_id": "chunk-123", "excerpt": "Compare totals."}], []
        )
        self.assertEqual(result.citation_chunk_ids, ["chunk-123"])
        self.assertEqual((input_tokens, output_tokens), (21, 8))
        args = post.call_args
        self.assertTrue(args.args[0].endswith("/responses"))
        self.assertFalse(args.kwargs["json"]["store"])
        self.assertEqual(args.kwargs["json"]["text"]["format"]["type"], "json_schema")
        schema = args.kwargs["json"]["text"]["format"]["schema"]
        self.assertEqual(set(schema["required"]), {"answer", "citation_chunk_ids", "abstain"})

    @patch("apps.llm.providers.httpx.post")
    def test_malformed_provider_output_is_rejected(self, post):
        post.return_value = type("Response", (), {
            "status_code": 200,
            "headers": {},
            "is_success": True,
            "json": lambda self: {"output": [{"type": "message", "content": [{"type": "output_text", "text": "{broken"}]}]},
        })()
        with self.assertRaises(InvalidProviderResponse):
            self.provider.answer("Question?", [{"chunk_id": "c", "excerpt": "text"}])

    @override_settings(OPENAI_API_KEY="", GEMINI_API_KEY="")
    def test_provider_is_not_configured_without_a_secret(self):
        with self.assertRaises(ProviderNotConfigured):
            get_provider()


class GeminiAdapterTests(SimpleTestCase):
    def setUp(self):
        self.provider = GeminiProvider("test-key", "gemini-test-generation", "gemini-test-embedding", 1536)

    @patch("apps.llm.providers.httpx.post")
    def test_embedding_and_generation_success_use_native_endpoints_and_schema(self, post):
        vector = [0.25] * 1536
        answer = GroundedAnswer(answer="Use the approved fictional process.", citation_chunk_ids=["c-1"], abstain=False)
        post.side_effect = [
            type("Response", (), {"status_code": 200, "headers": {}, "is_success": True,
                                   "json": lambda self: {"embedding": {"values": vector}}})(),
            type("Response", (), {"status_code": 200, "headers": {}, "is_success": True,
                                   "json": lambda self: {"candidates": [{"content": {"parts": [{"text": answer.model_dump_json()}]}}],
                                                         "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 8}}})(),
        ]
        document_vector = self.provider.embed(["synthetic document"])[0]
        self.assertEqual(len(document_vector), 1536)
        self.assertAlmostEqual(sum(value * value for value in document_vector), 1.0, places=6)
        result, prompt_tokens, output_tokens = self.provider.answer("Question", [{"chunk_id": "c-1", "excerpt": "Evidence"}])
        self.assertEqual(result, answer)
        self.assertEqual((prompt_tokens, output_tokens), (12, 8))
        self.assertIn("gemini-test-embedding:embedContent", post.call_args_list[0].args[0])
        self.assertEqual(post.call_args_list[0].kwargs["json"]["outputDimensionality"], 1536)
        self.assertIn("gemini-test-generation:generateContent", post.call_args_list[1].args[0])
        self.assertEqual(post.call_args_list[1].kwargs["json"]["generationConfig"]["responseMimeType"], "application/json")
        self.assertNotIn("additionalProperties", post.call_args_list[1].kwargs["json"]["generationConfig"]["responseSchema"])

    @patch("apps.llm.providers.httpx.post")
    def test_query_embedding_uses_retrieval_query_task_and_validates_dimensions(self, post):
        post.return_value = type("Response", (), {"status_code": 200, "headers": {}, "is_success": True,
                                                  "json": lambda self: {"embedding": {"values": [0.5] * 1536}}})()
        vector = self.provider.embed_query("synthetic query")
        self.assertEqual(len(vector), 1536)
        self.assertEqual(post.call_args.kwargs["json"]["taskType"], "RETRIEVAL_QUERY")
        post.return_value = type("Response", (), {"status_code": 200, "headers": {}, "is_success": True,
                                                  "json": lambda self: {"embedding": {"values": [0.5] * 10}}})()
        with self.assertRaises(InvalidProviderResponse):
            self.provider.embed_query("synthetic query")

    @patch("apps.llm.providers.httpx.post")
    def test_invalid_generation_response_is_rejected(self, post):
        post.return_value = type("Response", (), {"status_code": 200, "headers": {}, "is_success": True,
                                                  "json": lambda self: {"candidates": [{"content": {"parts": [{"text": "{bad"}]}}]}})()
        with self.assertRaises(InvalidProviderResponse):
            self.provider.answer("Question", [])

    @patch("apps.llm.providers.time.sleep")
    @patch("apps.llm.providers.httpx.post")
    def test_rate_limit_retries_then_succeeds(self, post, sleep):
        ok = type("Response", (), {"status_code": 200, "headers": {}, "is_success": True,
                                    "json": lambda self: {"embedding": {"values": [1.0] * 1536}}})()
        limited = type("Response", (), {"status_code": 429, "headers": {}, "is_success": False, "json": lambda self: {}})()
        post.side_effect = [limited, ok]
        self.assertEqual(len(self.provider.embed(["x"])[0]), 1536)
        self.assertEqual(post.call_count, 2)

    @patch("apps.llm.providers.httpx.post")
    def test_authentication_failure_is_not_retried_or_exposed(self, post):
        post.return_value = type("Response", (), {"status_code": 401, "headers": {}, "is_success": False, "json": lambda self: {}})()
        with self.assertRaises(ProviderError) as raised:
            self.provider.embed(["x"])
        self.assertEqual(post.call_count, 1)
        self.assertNotIn("test-key", str(raised.exception))

    @patch("apps.llm.providers.time.sleep")
    @patch("apps.llm.providers.httpx.post", side_effect=httpx.ReadTimeout("timed out"))
    def test_timeout_retries_and_maps_to_safe_unavailable_error(self, post, sleep):
        with self.assertRaises(ProviderUnavailable):
            self.provider.embed(["x"])
        self.assertEqual(post.call_count, 3)

    @override_settings(LLM_PROVIDER="gemini", EMBEDDING_PROVIDER="openai", GEMINI_API_KEY="g-key", OPENAI_API_KEY="o-key")
    def test_generation_and_embedding_providers_are_selected_independently(self):
        provider = get_provider()
        self.assertEqual(provider.name, "gemini")
        self.assertEqual(provider.embedding_provider, "openai")
        self.assertEqual(provider.chat_model, "gemini-3.5-flash-lite")
        self.assertEqual(provider.embedding_model, "text-embedding-3-small")
