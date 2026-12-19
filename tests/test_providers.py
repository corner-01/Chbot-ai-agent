import os
import unittest
from unittest.mock import patch

from app.providers import build_chat_model


class ProviderTests(unittest.TestCase):
    def test_local_provider_uses_configured_url_model_and_gpu(self):
        with patch.dict(
            os.environ,
            {
                "CHBOT_PROVIDER": "ollama",
                "OLLAMA_BASE_URL": "http://127.0.0.1:11437",
                "OLLAMA_MODEL": "local-example",
                "OLLAMA_NUM_GPU": "0",
            },
        ):
            model = build_chat_model()
        self.assertEqual(model.base_url, "http://127.0.0.1:11437")
        self.assertEqual(model.model, "local-example")
        self.assertEqual(model.num_gpu, 0)

    def test_openai_compatible_provider_needs_an_explicit_base_url(self):
        with patch.dict(
            os.environ,
            {
                "CHBOT_PROVIDER": "openai",
                "CHBOT_OPENAI_BASE_URL": "",
                "CHBOT_OPENAI_MODEL": "local-chat",
                "CHBOT_OPENAI_API_KEY": "test",
            },
        ):
            with self.assertRaises(ValueError):
                build_chat_model()
            os.environ["CHBOT_OPENAI_BASE_URL"] = "http://127.0.0.1:1234/v1"
            model = build_chat_model()
            self.assertEqual(model.model_name, "local-chat")
            self.assertEqual(model.openai_api_base, "http://127.0.0.1:1234/v1")
