from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

DEFAULT_AGENT_SERVICE_HOST = "agent-service"
DEFAULT_AGENT_SERVICE_PORT = 8000
DEFAULT_IDENTITY_SERVICE_HOST = "identity-service"
DEFAULT_IDENTITY_SERVICE_PORT = 8000
DEFAULT_AGENT_SERVICE_URL = (
    f"http://{DEFAULT_AGENT_SERVICE_HOST}:{DEFAULT_AGENT_SERVICE_PORT}"
)
DEFAULT_IDENTITY_SERVICE_URL = (
    f"http://{DEFAULT_IDENTITY_SERVICE_HOST}:{DEFAULT_IDENTITY_SERVICE_PORT}"
)
DEFAULT_IDENTITY_JWKS_URL = (
    f"http://{DEFAULT_IDENTITY_SERVICE_HOST}:{DEFAULT_IDENTITY_SERVICE_PORT}"
    "/.well-known/jwks.json"
)


@dataclass(frozen=True)
class PlatformGatewaySettings:
    agent_service_url: str = DEFAULT_AGENT_SERVICE_URL
    identity_service_url: str = DEFAULT_IDENTITY_SERVICE_URL
    identity_jwks_url: str = DEFAULT_IDENTITY_JWKS_URL
    identity_jwks_cache_seconds: int = 300
    identity_token_issuer: str = "luban-identity-broker"
    token_audience: str = "platform-gateway"
    service_client_id: str = "platform-gateway"
    service_client_secret: str = ""
    delegation_audience: str = "tool-gateway"
    workload_token_path: str = ""
    dev_signing_key_path: str = ""
    dev_user: str = "dev.operator"
    policy_path: str = ""
    chat_response_timeout_seconds: float = 30.0
    # SPEC-076 R-7: a bounded read-only diagnosis fans out up to
    # AGENT_ORCHESTRATION_MAX_STEPS member turns plus a synthesis, so it needs a
    # longer proxy budget than a single chat turn (mirrors the incident-triage
    # long-read class, not chat's 30s).
    diagnose_response_timeout_seconds: float = 120.0
    # SPEC-077 R-7 / OQ-7: the operator-initiated staging turn is one executor
    # model call against a real remote provider — shorter than a full diagnose
    # fan-out but still a live provider turn. It gets a dedicated budget (the
    # v0.57.0 live-check observed ~140s for a bounded diagnosis, over the 120s
    # diagnose code default), so the proxy never ReadTimeouts a legitimate stage.
    remediate_response_timeout_seconds: float = 300.0
    require_auth: bool = True
    target_authorization_enabled: bool = False
    authorization_workload_token_path: str = ""
    audit_service_url: str = ""
    audit_client_id: str = "platform-gateway"
    audit_client_secret: str = ""
    incident_service_url: str = ""
    incident_client_id: str = "platform-gateway"
    incident_client_secret: str = ""
    incident_triage_timeout_seconds: float = 120.0
    # Workspace transparency proxies (SPEC-019 R-4): read-only inventory
    # surfaces for the portal. Empty URL = proxy disabled (503).
    tool_gateway_url: str = ""
    skills_hub_url: str = ""
    skills_client_id: str = "platform-gateway"
    skills_client_secret: str = ""
    # Policy-center approval inbox proxy (SPEC-090 R-3): the operator
    # surface for the tenth product's approvals. Empty URL = proxy
    # disabled (503), the SPEC-019 R-4 additive-proxy pattern.
    policy_center_url: str = ""

    @classmethod
    def from_env(cls) -> "PlatformGatewaySettings":
        return cls(
            target_authorization_enabled=os.getenv("PLATFORM_GATEWAY_TARGET_AUTHORIZATION_ENABLED", "false").strip().lower() == "true",
            authorization_workload_token_path=os.getenv("PLATFORM_GATEWAY_AUTHORIZATION_WORKLOAD_TOKEN_PATH", ""),
            agent_service_url=os.getenv(
                "AGENT_SERVICE_URL",
                DEFAULT_AGENT_SERVICE_URL,
            ),
            identity_service_url=os.getenv(
                "IDENTITY_SERVICE_URL",
                DEFAULT_IDENTITY_SERVICE_URL,
            ),
            identity_jwks_url=os.getenv(
                "IDENTITY_JWKS_URL",
                DEFAULT_IDENTITY_JWKS_URL,
            ),
            identity_jwks_cache_seconds=int(
                os.getenv("IDENTITY_JWKS_CACHE_SECONDS", "300")
            ),
            identity_token_issuer=os.getenv(
                "IDENTITY_TOKEN_ISSUER", "luban-identity-broker"
            ),
            token_audience=os.getenv(
                "PLATFORM_GATEWAY_TOKEN_AUDIENCE", "platform-gateway"
            ),
            service_client_id=os.getenv(
                "PLATFORM_GATEWAY_SERVICE_CLIENT_ID", "platform-gateway"
            ),
            service_client_secret=os.getenv(
                "PLATFORM_GATEWAY_SERVICE_CLIENT_SECRET", ""
            ),
            delegation_audience=os.getenv(
                "PLATFORM_GATEWAY_DELEGATION_AUDIENCE", "tool-gateway"
            ),
            workload_token_path=os.getenv("PLATFORM_GATEWAY_WORKLOAD_TOKEN_PATH", ""),
            dev_signing_key_path=os.getenv("PLATFORM_GATEWAY_DEV_SIGNING_KEY_PATH", ""),
            dev_user=os.getenv("PLATFORM_GATEWAY_DEV_USER", "dev.operator"),
            policy_path=os.getenv("PLATFORM_GATEWAY_POLICY_PATH", ""),
            chat_response_timeout_seconds=float(
                os.getenv("CHAT_RESPONSE_TIMEOUT_SECONDS", "30")
            ),
            diagnose_response_timeout_seconds=float(
                os.getenv("PLATFORM_GATEWAY_DIAGNOSE_TIMEOUT_SECONDS", "120")
            ),
            remediate_response_timeout_seconds=float(
                os.getenv("PLATFORM_GATEWAY_REMEDIATE_TIMEOUT_SECONDS", "300")
            ),
            require_auth=os.getenv("PLATFORM_GATEWAY_REQUIRE_AUTH", "true")
            .strip()
            .lower()
            in {"1", "true", "yes", "on"},
            audit_service_url=os.getenv("PLATFORM_GATEWAY_AUDIT_SERVICE_URL", ""),
            audit_client_id=os.getenv(
                "PLATFORM_GATEWAY_AUDIT_CLIENT_ID", "platform-gateway"
            ),
            audit_client_secret=os.getenv(
                "PLATFORM_GATEWAY_AUDIT_CLIENT_SECRET", ""
            ),
            incident_service_url=os.getenv(
                "PLATFORM_GATEWAY_INCIDENT_SERVICE_URL", ""
            ),
            incident_client_id=os.getenv(
                "PLATFORM_GATEWAY_INCIDENT_CLIENT_ID", "platform-gateway"
            ),
            incident_client_secret=os.getenv(
                "PLATFORM_GATEWAY_INCIDENT_CLIENT_SECRET", ""
            ),
            incident_triage_timeout_seconds=float(
                os.getenv("PLATFORM_GATEWAY_INCIDENT_TRIAGE_TIMEOUT_SECONDS", "120")
            ),
            tool_gateway_url=os.getenv("PLATFORM_GATEWAY_TOOL_GATEWAY_URL", ""),
            skills_hub_url=os.getenv("PLATFORM_GATEWAY_SKILLS_HUB_URL", ""),
            skills_client_id=os.getenv(
                "PLATFORM_GATEWAY_SKILLS_CLIENT_ID", "platform-gateway"
            ),
            skills_client_secret=os.getenv(
                "PLATFORM_GATEWAY_SKILLS_CLIENT_SECRET", ""
            ),
            policy_center_url=os.getenv("PLATFORM_GATEWAY_POLICY_CENTER_URL", ""),
        )


@lru_cache(maxsize=1)
def get_settings() -> PlatformGatewaySettings:
    return PlatformGatewaySettings.from_env()
