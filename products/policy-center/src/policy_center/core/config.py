"""Environment-driven settings for policy-center (SPEC-089 R-1/R-2/R-5).

Frozen dataclass, env-only, ``from_env()`` + cached ``get_settings()`` — the
house configuration pattern. ``validate()`` runs at startup so a misconfigured
deployment fails loudly instead of serving decisions with no caller
authentication (fail-closed: an enabled service without a machine token never
answers an evaluation).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

STORE_BACKENDS = frozenset({"memory", "postgres"})


def parse_bool(raw: str) -> bool:
    """Boolean knob accepting the house ``true/false`` vocabulary."""
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def parse_positive_int(raw: str, name: str) -> int:
    """Integer knob that must be positive (e.g. the approval TTL)."""
    value = int(raw)
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


@dataclass(frozen=True)
class PolicyCenterSettings:
    """Frozen settings loaded from environment variables."""

    # OQ-5: default-off. While off the decision/approval routes are not
    # registered, so a consumer's call fails and it denies (never an allow).
    enabled: bool = False
    # House path-config convention: set + valid -> load it; set + missing or
    # invalid -> PolicyLoadError (no silent fallback); unset -> packaged default.
    policy_path: str = ""
    # R-5: static machine bearer token, provisioned into a Secret by deploy.sh.
    machine_token: str = ""
    # OQ-2: policy-center's own store; memory backend serves tests.
    store_backend: str = "memory"
    db_url: str = ""
    # OQ-4: TTL authority is service-side; the client sends no TTL.
    approval_ttl_seconds: int = 3600
    # R-2 decide audience: human identity-broker JWT validated via JWKS.
    # Unconfigured JWKS/issuer makes the decide route fail closed (401) —
    # create/look-up (machine audience) are unaffected.
    identity_issuer_url: str = ""
    identity_audience: str = "policy-center"
    identity_jwks_url: str = ""
    identity_jwks_cache_seconds: int = 300

    @classmethod
    def from_env(cls) -> "PolicyCenterSettings":
        return cls(
            enabled=parse_bool(os.getenv("POLICY_CENTER_ENABLED", "false")),
            policy_path=os.getenv("POLICY_CENTER_POLICY_PATH", ""),
            machine_token=os.getenv("POLICY_CENTER_MACHINE_TOKEN", ""),
            store_backend=os.getenv(
                "POLICY_CENTER_STORE_BACKEND", "memory"
            ).strip().lower(),
            db_url=os.getenv("POLICY_CENTER_DB_URL", ""),
            approval_ttl_seconds=parse_positive_int(
                os.getenv("POLICY_CENTER_APPROVAL_TTL_SECONDS", "3600"),
                "POLICY_CENTER_APPROVAL_TTL_SECONDS",
            ),
            identity_issuer_url=os.getenv("POLICY_CENTER_IDENTITY_ISSUER_URL", ""),
            identity_audience=os.getenv(
                "POLICY_CENTER_IDENTITY_AUDIENCE", "policy-center"
            ),
            identity_jwks_url=os.getenv("POLICY_CENTER_IDENTITY_JWKS_URL", ""),
            identity_jwks_cache_seconds=parse_positive_int(
                os.getenv("POLICY_CENTER_IDENTITY_JWKS_CACHE_SECONDS", "300"),
                "POLICY_CENTER_IDENTITY_JWKS_CACHE_SECONDS",
            ),
        )

    def validate(self) -> None:
        """Startup validation — raise on a configuration that cannot fail closed."""
        if self.store_backend not in STORE_BACKENDS:
            raise ValueError(
                "POLICY_CENTER_STORE_BACKEND must be one of "
                f"{sorted(STORE_BACKENDS)}, got {self.store_backend!r}"
            )
        if self.store_backend == "postgres" and not self.db_url:
            raise ValueError(
                "POLICY_CENTER_DB_URL is required when the store backend is postgres"
            )
        if self.enabled and not self.machine_token:
            raise ValueError(
                "POLICY_CENTER_MACHINE_TOKEN is required when POLICY_CENTER_ENABLED "
                "is true — an enabled service must authenticate every caller"
            )


@lru_cache(maxsize=1)
def get_settings() -> PolicyCenterSettings:
    return PolicyCenterSettings.from_env()