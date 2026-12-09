"""SPEC-083 composition-catalog contract for gateway tool metadata.

The agent-platform's bounded proposal catalog (remediation_composition.
build_catalog) admits only write/admin tools whose description is at most
512 characters and rejects the WHOLE catalog otherwise — the same strict
discovery the production tier-2 freeform path uses. A single over-long
description therefore disables freeform composition for every profile.

These proofs pin the gateway side of that contract across the whole
admitted surface, so a future description edit can never silently break
live composition again (the SPEC-083 live acceptance gate caught web.type
at 540 characters against the 512 bound).
"""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch


def _full_registry():
    from tool_gateway.app import _build_tool_registry
    from tool_gateway.core.config import get_settings

    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GATEWAY_")
    }
    env.update({
        "GATEWAY_K8S_ENABLED": "true",
        "GATEWAY_MUTATING_TOOLS_ENABLED": "true",
        "GATEWAY_BROWSER_ENABLED": "true",
        "GATEWAY_HTTP_ENABLED": "true",
        "GATEWAY_SECRETS_ENABLED": "true",
        "GATEWAY_ANSIBLE_NATIVE_ENABLED": "true",
        "GATEWAY_SERVICENOW_ENABLED": "true",
        "GATEWAY_SKILLS_SERVICE_URL": "http://skills.invalid",
        "GATEWAY_INCIDENTS_SERVICE_URL": "http://incidents.invalid",
    })
    with patch.dict(os.environ, env, clear=True):
        get_settings.cache_clear()
        try:
            registry, _browser = _build_tool_registry()
        finally:
            get_settings.cache_clear()
    return registry


class CompositionCatalogContractTests(unittest.TestCase):
    def test_write_admin_descriptions_within_catalog_bound(self) -> None:
        registry = _full_registry()
        definitions = registry.list_definitions()
        self.assertTrue(definitions)
        mutating = [d for d in definitions if d.risk_level in ("write", "admin")]
        # The rehearsal primitive and the historical offender must both be
        # present, so the bound check is sensitive, not vacuous.
        names = {d.name for d in mutating}
        self.assertIn("k8s.delete_pod", names)
        self.assertIn("web.type", names)
        for definition in mutating:
            self.assertLessEqual(
                len(definition.description), 512,
                "%s description exceeds the SPEC-083 catalog bound" % definition.name)
            self.assertLessEqual(len(definition.name), 128)

    def test_web_type_description_keeps_safety_semantics(self) -> None:
        registry = _full_registry()
        definition = next(d for d in registry.list_definitions()
                          if d.name == "web.type")
        # Trimming to the bound must never drop the safety-critical clauses.
        self.assertIn("Write tier", definition.description)
        self.assertIn("operator confirmation", definition.description)
        self.assertIn("allowlist", definition.description)
        self.assertIn("Never type credentials", definition.description)
        self.assertIn("web.fill_credential", definition.description)


if __name__ == "__main__":
    unittest.main()