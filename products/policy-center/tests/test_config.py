"""Settings tests (SPEC-089 R-1/R-2/R-5): env-only, frozen, fail-closed."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from policy_center.core.config import (
    PolicyCenterSettings,
    get_settings,
    parse_bool,
    parse_positive_int,
)


class DefaultsTests(unittest.TestCase):
    def test_default_off_and_memory_store(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            settings = PolicyCenterSettings.from_env()
        self.assertFalse(settings.enabled)
        self.assertEqual(settings.store_backend, "memory")
        self.assertEqual(settings.approval_ttl_seconds, 3600)
        self.assertEqual(settings.machine_token, "")
        self.assertEqual(settings.policy_path, "")
        self.assertEqual(settings.identity_audience, "policy-center")

    def test_settings_are_frozen(self) -> None:
        settings = PolicyCenterSettings()
        with self.assertRaises(Exception):
            settings.enabled = True  # type: ignore[misc]

    def test_env_overrides(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "POLICY_CENTER_ENABLED": "true",
                "POLICY_CENTER_MACHINE_TOKEN": "t",
                "POLICY_CENTER_STORE_BACKEND": "POSTGRES",
                "POLICY_CENTER_DB_URL": "postgresql://x",
                "POLICY_CENTER_APPROVAL_TTL_SECONDS": "60",
                "POLICY_CENTER_POLICY_PATH": "/etc/policy.yaml",
            },
            clear=True,
        ):
            settings = PolicyCenterSettings.from_env()
        self.assertTrue(settings.enabled)
        self.assertEqual(settings.store_backend, "postgres")
        self.assertEqual(settings.approval_ttl_seconds, 60)
        self.assertEqual(settings.policy_path, "/etc/policy.yaml")

    def test_get_settings_is_cached(self) -> None:
        get_settings.cache_clear()
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIs(get_settings(), get_settings())
        get_settings.cache_clear()


class ValidationTests(unittest.TestCase):
    def test_enabled_without_token_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            PolicyCenterSettings(enabled=True).validate()

    def test_enabled_with_token_passes(self) -> None:
        PolicyCenterSettings(enabled=True, machine_token="t").validate()

    def test_disabled_without_token_passes(self) -> None:
        PolicyCenterSettings().validate()

    def test_postgres_requires_dsn(self) -> None:
        with self.assertRaises(ValueError):
            PolicyCenterSettings(store_backend="postgres").validate()
        PolicyCenterSettings(
            store_backend="postgres", db_url="postgresql://x"
        ).validate()

    def test_unknown_backend_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            PolicyCenterSettings(store_backend="sqlite").validate()


class KnobParsingTests(unittest.TestCase):
    def test_bool_vocabulary(self) -> None:
        for raw in ("true", "TRUE", "1", "yes", "on"):
            self.assertTrue(parse_bool(raw))
        for raw in ("false", "0", "no", "off", ""):
            self.assertFalse(parse_bool(raw))

    def test_positive_int_rejects_zero_and_negative(self) -> None:
        self.assertEqual(parse_positive_int("3600", "K"), 3600)
        for raw in ("0", "-1"):
            with self.assertRaises(ValueError):
                parse_positive_int(raw, "K")

    def test_non_numeric_ttl_fails_at_load(self) -> None:
        with mock.patch.dict(
            os.environ, {"POLICY_CENTER_APPROVAL_TTL_SECONDS": "soon"}, clear=True
        ):
            with self.assertRaises(ValueError):
                PolicyCenterSettings.from_env()

    def test_identity_jwks_knobs(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            settings = PolicyCenterSettings.from_env()
        self.assertEqual(settings.identity_jwks_url, "")
        self.assertEqual(settings.identity_jwks_cache_seconds, 300)
        with mock.patch.dict(
            os.environ,
            {
                "POLICY_CENTER_IDENTITY_JWKS_URL": "http://identity/jwks",
                "POLICY_CENTER_IDENTITY_JWKS_CACHE_SECONDS": "60",
            },
            clear=True,
        ):
            settings = PolicyCenterSettings.from_env()
        self.assertEqual(settings.identity_jwks_url, "http://identity/jwks")
        self.assertEqual(settings.identity_jwks_cache_seconds, 60)
        with mock.patch.dict(
            os.environ, {"POLICY_CENTER_IDENTITY_JWKS_CACHE_SECONDS": "0"}, clear=True
        ):
            with self.assertRaises(ValueError):
                PolicyCenterSettings.from_env()


if __name__ == "__main__":
    unittest.main()