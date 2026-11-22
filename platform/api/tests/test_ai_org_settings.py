from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.fernet import Fernet

from app.services.ai_reply import get_org_ai_settings
from app.services.wa_crypto import encrypt_text


class TestOrgAiSettings(unittest.TestCase):
    def setUp(self):
        self.crypto_settings = SimpleNamespace(
            wa_creds_fernet_key=Fernet.generate_key().decode("ascii"),
            jwt_secret="test-secret",
        )

    def test_org_key_overrides_platform_openai_compatible_key_without_mutating_defaults(self):
        with patch("app.services.wa_crypto.get_settings", return_value=self.crypto_settings):
            policy = SimpleNamespace(
                llm_api_key_enc=encrypt_text("business-key"),
                llm_settings={
                    "provider": "openai_compatible",
                    "model": "business-model",
                    "temperature": 0.8,
                },
            )
            platform = {
                "provider": "openai_compatible",
                "api_key": "platform-key",
                "base_url": "https://api.example.test/v1",
            }

            resolved = get_org_ai_settings(
                None, "org-1", policy=policy, platform=platform
            )

        self.assertEqual(resolved["api_key"], "business-key")
        self.assertEqual(resolved["model"], "business-model")
        self.assertEqual(resolved["temperature"], 0.8)
        self.assertEqual(resolved["base_url"], platform["base_url"])
        self.assertEqual(platform["api_key"], "platform-key")

    def test_org_key_overrides_gemini_key(self):
        with patch("app.services.wa_crypto.get_settings", return_value=self.crypto_settings):
            policy = SimpleNamespace(llm_api_key_enc=encrypt_text("business-gemini-key"))
            resolved = get_org_ai_settings(
                None,
                "org-1",
                policy=policy,
                platform={
                    "provider": "gemini",
                    "api_key": "platform-openai-key",
                    "gemini_api_key": "platform-gemini-key",
                },
            )

        self.assertEqual(resolved["gemini_api_key"], "business-gemini-key")
        self.assertEqual(resolved["api_key"], "platform-openai-key")

    def test_org_provider_and_model_override_platform_without_mutating_it(self):
        platform = {
            "provider": "openai_compatible",
            "api_key": "platform-key",
            "base_url": "https://api.example.test/v1",
            "model": "platform-model",
            "temperature": 0.4,
        }
        policy = SimpleNamespace(
            llm_settings={
                "provider": "gemini",
                "gemini_model": "business-gemini-model",
                "temperature": 0.9,
            },
            llm_api_key_enc="",
            llm_gemini_api_key_enc="",
        )

        resolved = get_org_ai_settings(None, "org-1", policy=policy, platform=platform)

        self.assertEqual(resolved["provider"], "gemini")
        self.assertEqual(resolved["gemini_model"], "business-gemini-model")
        self.assertEqual(resolved["temperature"], 0.9)
        self.assertEqual(resolved["api_key"], "platform-key")
        self.assertEqual(platform["provider"], "openai_compatible")

    def test_missing_org_key_inherits_platform_key(self):
        platform = {"provider": "openai_compatible", "api_key": "platform-key"}

        resolved = get_org_ai_settings(
            None,
            "org-1",
            policy=SimpleNamespace(llm_api_key_enc=""),
            platform=platform,
        )

        self.assertEqual(resolved, platform)


if __name__ == "__main__":
    unittest.main()
