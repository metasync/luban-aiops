"""HTTP route tests for skills-hub (SPEC-014 R-2/R-3).

Drives the real FastAPI app through TestClient with one local source on a
temp directory; the sync loop performs the first cycle during lifespan, so
tests poll the auth-exempt status endpoint until the snapshot is served.
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from skills_hub.app import create_app
from skills_hub.core.config import get_settings
from skills_hub.services.ingestion import ingest_directory

QUERY_CLIENTS = "tool-gateway=tg-secret"

DOC_POD = """---
title: KubePodNotReady
description: Pod stuck not ready — triage steps.
tags: [kubernetes, KubePodNotReady]
---

Check pod events and container status.
"""

DOC_NODE = """---
title: NodeDebugging
description: Node level debugging guide.
---

Start with node conditions.
"""


def _basic(client_id: str, secret: str) -> str:
    raw = f"{client_id}:{secret}".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


class SkillsRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "KubePodNotReady.md").write_text(DOC_POD)
        (self.root / "NodeDebugging.md").write_text(DOC_NODE)

        sources = json.dumps(
            [{"source_id": "sre-alerting", "type": "local", "path": str(self.root)}]
        )
        self._patcher = patch.dict(
            os.environ,
            {
                "SKILLS_STORE_BACKEND": "memory",
                "SKILLS_SOURCES": sources,
                "SKILLS_QUERY_CLIENTS": QUERY_CLIENTS,
                "SKILLS_SYNC_INTERVAL_SECONDS": "3600",
            },
        )
        self._patcher.start()
        get_settings.cache_clear()
        self._client_cm = TestClient(create_app())
        self.client = self._client_cm.__enter__()
        self._wait_synced()

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)
        get_settings.cache_clear()
        self._patcher.stop()
        self._tmp.cleanup()

    def _wait_synced(self, expected: int = 2, timeout: float = 5.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            body = self.client.get("/api/v1/skills/status").json()
            for source in body["sources"]:
                if source["accepted"] >= expected or source["last_error"]:
                    return
            time.sleep(0.05)
        raise AssertionError("source did not sync in time")

    @property
    def auth(self) -> dict[str, str]:
        return {"authorization": _basic("tool-gateway", "tg-secret")}

    # --- List -------------------------------------------------------------

    def test_list_requires_auth(self) -> None:
        response = self.client.get("/api/v1/skills")
        self.assertEqual(response.status_code, 401)

    def test_list_rejects_bad_credential(self) -> None:
        response = self.client.get(
            "/api/v1/skills",
            headers={"authorization": _basic("tool-gateway", "wrong")},
        )
        self.assertEqual(response.status_code, 401)

    def test_list_returns_summaries_without_body(self) -> None:
        response = self.client.get("/api/v1/skills", headers=self.auth)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["total"], 2)
        ids = [s["skill_id"] for s in body["skills"]]
        self.assertEqual(
            ids,
            ["sre-alerting/kubepodnotready", "sre-alerting/nodedebugging"],
        )
        self.assertNotIn("body", body["skills"][0])
        self.assertEqual(body["skills"][0]["source_id"], "sre-alerting")

    def test_list_filters_by_tag(self) -> None:
        response = self.client.get(
            "/api/v1/skills?tag=kubepodnotready", headers=self.auth
        )
        self.assertEqual(response.json()["total"], 1)

    def test_list_rejects_out_of_range_limit(self) -> None:
        response = self.client.get("/api/v1/skills?limit=101", headers=self.auth)
        self.assertEqual(response.status_code, 400)

    def test_list_rejects_negative_offset(self) -> None:
        response = self.client.get("/api/v1/skills?offset=-1", headers=self.auth)
        self.assertEqual(response.status_code, 400)

    # --- Search -------------------------------------------------------------

    def test_search_ranks_and_carries_provenance(self) -> None:
        response = self.client.get(
            "/api/v1/skills/search?q=KubePodNotReady", headers=self.auth
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["total"], 1)
        hit = body["matches"][0]
        self.assertEqual(hit["skill_id"], "sre-alerting/kubepodnotready")
        self.assertEqual(hit["source_id"], "sre-alerting")
        self.assertEqual(hit["source_path"], "KubePodNotReady.md")
        self.assertEqual(hit["source_ref"], "local")
        self.assertIn("updated_at", hit)
        self.assertIn("excerpt", hit)
        self.assertLessEqual(len(hit["excerpt"]), 401)
        self.assertNotIn("body", hit)

    def test_search_empty_result_is_success(self) -> None:
        response = self.client.get(
            "/api/v1/skills/search?q=zzz-not-a-skill", headers=self.auth
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["matches"], [])
        self.assertEqual(body["total"], 0)

    def test_search_requires_q(self) -> None:
        response = self.client.get("/api/v1/skills/search?q=", headers=self.auth)
        self.assertEqual(response.status_code, 400)

    def test_search_rejects_out_of_range_limit(self) -> None:
        response = self.client.get(
            "/api/v1/skills/search?q=pod&limit=21", headers=self.auth
        )
        self.assertEqual(response.status_code, 400)

    def test_search_requires_auth(self) -> None:
        response = self.client.get("/api/v1/skills/search?q=pod")
        self.assertEqual(response.status_code, 401)

    # --- Get ----------------------------------------------------------------

    def test_get_returns_full_record_with_body(self) -> None:
        response = self.client.get(
            "/api/v1/skills/sre-alerting/kubepodnotready", headers=self.auth
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["title"], "KubePodNotReady")
        self.assertIn("Check pod events", body["body"])

    def test_get_unknown_id_returns_404(self) -> None:
        response = self.client.get(
            "/api/v1/skills/sre-alerting/nope", headers=self.auth
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "SKILL_NOT_FOUND")

    # --- Status / health ------------------------------------------------------

    def test_status_is_auth_exempt_and_reports_source(self) -> None:
        response = self.client.get("/api/v1/skills/status")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["store_backend"], "memory")
        (source,) = body["sources"]
        self.assertEqual(source["source_id"], "sre-alerting")
        self.assertEqual(source["accepted"], 2)
        self.assertEqual(source["rejections"], [])
        self.assertEqual(source["ref"], "local")

    def test_health_live(self) -> None:
        response = self.client.get("/health/live")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_health_ready_reports_store(self) -> None:
        response = self.client.get("/health/ready")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["skill_count"], 2)
        self.assertEqual(body["source_count"], 1)

    # --- Usage audit trail (SPEC-029 R-2) --------------------------------------

    def _captured_events(self):
        return patch(
            "skills_hub.api.routes.skills.emit_audit_event"
        )

    def test_search_emits_skill_searched_event(self) -> None:
        with self._captured_events() as emit:
            response = self.client.get(
                "/api/v1/skills/search?q=KubePodNotReady&limit=5",
                headers={**self.auth, "x-request-id": "req-audit-1"},
            )
        self.assertEqual(response.status_code, 200)
        emit.assert_called_once()
        event = emit.call_args.args[1]
        self.assertEqual(event["event_type"], "skill_searched")
        self.assertEqual(event["outcome"], "success")
        self.assertEqual(event["service"], "skills-hub")
        self.assertEqual(event["actor"], "tool-gateway")
        self.assertEqual(event["request_id"], "req-audit-1")
        self.assertEqual(
            event["details"],
            {
                "query": "KubePodNotReady",
                "limit": 5,
                "result_count": 1,
                "skill_ids": ["sre-alerting/kubepodnotready"],
            },
        )

    def test_search_event_carries_optional_filters(self) -> None:
        with self._captured_events() as emit:
            self.client.get(
                "/api/v1/skills/search?q=pod&source=sre-alerting&tag=kubernetes",
                headers=self.auth,
            )
        event = emit.call_args.args[1]
        self.assertEqual(event["details"]["source"], "sre-alerting")
        self.assertEqual(event["details"]["tag"], "kubernetes")

    def test_get_hit_emits_skill_retrieved_success(self) -> None:
        with self._captured_events() as emit:
            response = self.client.get(
                "/api/v1/skills/sre-alerting/kubepodnotready",
                headers={**self.auth, "x-request-id": "req-audit-2"},
            )
        self.assertEqual(response.status_code, 200)
        event = emit.call_args.args[1]
        self.assertEqual(event["event_type"], "skill_retrieved")
        self.assertEqual(event["outcome"], "success")
        self.assertEqual(event["actor"], "tool-gateway")
        self.assertEqual(event["request_id"], "req-audit-2")
        self.assertEqual(
            event["details"],
            {
                "skill_id": "sre-alerting/kubepodnotready",
                "source": "sre-alerting",
            },
        )

    def test_get_miss_emits_skill_retrieved_error(self) -> None:
        with self._captured_events() as emit:
            response = self.client.get(
                "/api/v1/skills/sre-alerting/nope", headers=self.auth
            )
        self.assertEqual(response.status_code, 404)
        event = emit.call_args.args[1]
        self.assertEqual(event["event_type"], "skill_retrieved")
        self.assertEqual(event["outcome"], "error")
        self.assertEqual(
            event["details"],
            {"skill_id": "sre-alerting/nope", "reason": "not_found"},
        )

    def test_list_and_auth_failures_do_not_emit(self) -> None:
        with self._captured_events() as emit:
            self.client.get("/api/v1/skills", headers=self.auth)
            self.client.get("/api/v1/skills/search?q=pod")  # 401
            self.client.get("/api/v1/skills/sre-alerting/kubepodnotready")  # 401
        emit.assert_not_called()

    # --- Validate (SPEC-044 R-2) ----------------------------------------------

    def _validate(self, document: str, headers=None):
        return self.client.post(
            "/api/v1/skills/validate",
            json={"document": document},
            headers=headers if headers is not None else self.auth,
        )

    def test_validate_requires_auth(self) -> None:
        response = self._validate(DOC_POD, headers={})
        self.assertEqual(response.status_code, 401)

    def test_validate_rejects_bad_credential(self) -> None:
        response = self._validate(
            DOC_POD, headers={"authorization": _basic("tool-gateway", "wrong")}
        )
        self.assertEqual(response.status_code, 401)

    def test_validate_accepts_valid_document(self) -> None:
        response = self._validate(DOC_POD)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"valid": True})

    def test_validate_rejects_missing_frontmatter(self) -> None:
        response = self._validate("no frontmatter here")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body["valid"])
        self.assertEqual(
            body["reason"], "missing or unterminated frontmatter"
        )

    def test_validate_rejects_oversize_description(self) -> None:
        document = f"---\ntitle: T\ndescription: {'x' * 501}\n---\nbody\n"
        response = self._validate(document)
        body = response.json()
        self.assertFalse(body["valid"])
        self.assertEqual(body["reason"], "description exceeds 500 chars")

    def test_validate_rejects_bad_payload(self) -> None:
        response = self.client.post(
            "/api/v1/skills/validate", json={}, headers=self.auth
        )
        self.assertEqual(response.status_code, 400)
        response = self.client.post(
            "/api/v1/skills/validate",
            content="not json",
            headers={**self.auth, "content-type": "application/json"},
        )
        self.assertEqual(response.status_code, 400)

    def test_validate_is_read_only(self) -> None:
        # No store write, no sync trigger, no audit emission.
        with self._captured_events() as emit:
            self._validate(DOC_POD)
            self._validate("no frontmatter here")
        emit.assert_not_called()
        body = self.client.get("/api/v1/skills", headers=self.auth).json()
        self.assertEqual(body["total"], 2)


# SPEC-057 R-6 fixtures: a mixed browser+infra composition and its two
# single-target sub-skills. The browser leg declares a web_target; the infra leg
# declares risk_class: write with none, so the projection's conditional
# resolved_web_target has both a present and an absent case.
DOC_RESET = """---
title: Reset Password
description: Reset a user's password in the admin portal.
web_target: https://admin.internal/login
risk_class: write
---

Log in and reset the password.
"""

DOC_UNLOCK = """---
title: Lock Unlock User
description: Lock or unlock a user account over the infra API.
risk_class: write
---

Toggle the account lock.
"""

DOC_RUNBOOK = """---
title: Remediation Runbook
description: Reset the password then unlock the account.
kind: composition
sub_skills:
  - skill_id: samples/resetpassword
    note: Reset the password first.
  - skill_id: samples/lockunlockuser
---

On failure, report which sub-skill failed and stop.
"""


class CompositionReadPathTests(unittest.TestCase):
    """SPEC-057 R-6: ``get_skill`` projects a composition's ``sub_skills`` to a
    display view (each sub-skill's own title + declared target) beside the
    stored envelope — the ``search`` ``score``/``excerpt`` precedent. Read-path
    only: the authored item keeps ``skill_id`` + ``note``, nothing resolved is
    persisted, and a non-composition ``get_skill`` is byte-identical to before.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "ResetPassword.md").write_text(DOC_RESET)
        (self.root / "LockUnlockUser.md").write_text(DOC_UNLOCK)
        (self.root / "Runbook.md").write_text(DOC_RUNBOOK)
        sources = json.dumps(
            [{"source_id": "samples", "type": "local", "path": str(self.root)}]
        )
        self._patcher = patch.dict(
            os.environ,
            {
                "SKILLS_STORE_BACKEND": "memory",
                "SKILLS_SOURCES": sources,
                "SKILLS_QUERY_CLIENTS": QUERY_CLIENTS,
                "SKILLS_SYNC_INTERVAL_SECONDS": "3600",
            },
        )
        self._patcher.start()
        get_settings.cache_clear()
        self._client_cm = TestClient(create_app())
        self.client = self._client_cm.__enter__()
        self._wait_synced()

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)
        get_settings.cache_clear()
        self._patcher.stop()
        self._tmp.cleanup()

    def _wait_synced(self, expected: int = 3, timeout: float = 5.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            body = self.client.get("/api/v1/skills/status").json()
            for source in body["sources"]:
                if source["accepted"] >= expected or source["last_error"]:
                    return
            time.sleep(0.05)
        raise AssertionError("source did not sync in time")

    @property
    def auth(self) -> dict[str, str]:
        return {"authorization": _basic("tool-gateway", "tg-secret")}

    def test_get_composition_projects_each_sub_skill(self) -> None:
        response = self.client.get(
            "/api/v1/skills/samples/runbook", headers=self.auth
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["kind"], "composition")
        # The derived display risk_class (password-reset writes) rides along.
        self.assertEqual(body["risk_class"], "write")
        sub_skills = body["sub_skills"]
        # Declared order is preserved.
        self.assertEqual(
            [item["skill_id"] for item in sub_skills],
            ["samples/resetpassword", "samples/lockunlockuser"],
        )
        # Each item is enriched with its own sub-skill's title...
        self.assertEqual(sub_skills[0]["resolved_title"], "Reset Password")
        self.assertEqual(sub_skills[1]["resolved_title"], "Lock Unlock User")
        # ...and declared target where it has one (the infra leg has none).
        self.assertEqual(
            sub_skills[0]["resolved_web_target"],
            "https://admin.internal/login",
        )
        self.assertNotIn("resolved_web_target", sub_skills[1])

    def test_get_composition_keeps_the_authored_item(self) -> None:
        # The projection is read-path only: the authored note survives, the
        # un-noted item carries no note key, and nothing resolved is persisted
        # onto the sub-skill's own stored record.
        sub_skills = self.client.get(
            "/api/v1/skills/samples/runbook", headers=self.auth
        ).json()["sub_skills"]
        self.assertEqual(sub_skills[0]["note"], "Reset the password first.")
        self.assertNotIn("note", sub_skills[1])
        reset = self.client.get(
            "/api/v1/skills/samples/resetpassword", headers=self.auth
        ).json()
        self.assertNotIn("sub_skills", reset)
        self.assertNotIn("resolved_title", reset)

    def test_get_non_composition_is_byte_identical(self) -> None:
        # A single-target skill's record is returned verbatim — the exact key
        # set, with no sub_skills and no resolved_* — exactly as before v3.
        body = self.client.get(
            "/api/v1/skills/samples/resetpassword", headers=self.auth
        ).json()
        self.assertEqual(
            set(body),
            {
                "skill_id",
                "source_id",
                "source_path",
                "source_ref",
                "title",
                "description",
                "updated_at",
                "body",
                "web_target",
                "risk_class",
            },
        )


# SPEC-081 R-10: a published remediation-plan template is a *knowledge* skill
# carrying an additive ``remediation_plan`` (ordered proposal-only steps) plus the
# ``remediation-plan`` tag. The agent-platform lookup client queries
# ``GET /skills/search?q=<profile>&tag=remediation-plan&limit=5`` and reads
# ``remediation_plan`` off each match summary; these route tests pin that exact
# contract on the skills-hub side. agent-platform holds no skills_hub dependency,
# so the two products meet here — over the real HTTP route, not a shared import.
DOC_TEMPLATE = """---
title: Restore checkout
description: Proposal-only recovery for k8s pod degradation.
kind: knowledge
tags: [remediation-plan, k8s-pod-degradation]
remediation_plan:
  profile: k8s-pod-degradation
  steps:
    - tool_name: k8s.delete_pod
      arguments:
        namespace: default
        name: checkout
      intent: Proposal 1
      expected_postcondition: Target is healthy
    - tool_name: k8s.restart_deployment
      arguments:
        namespace: default
        name: checkout
      intent: Proposal 2
      expected_postcondition: Target is healthy
---

Historical k8s pod degradation recovery; execution completed, postcondition not_checked.
"""

# A same-topic knowledge skill WITHOUT the template or the remediation-plan tag.
# It matches the profile query, so only the tag filter can exclude it — proving
# the tag (not the query) narrows the lookup to published templates.
DOC_PLAIN_TRIAGE = """---
title: Pod degradation triage
description: Read-only triage for k8s pod degradation.
tags: [k8s-pod-degradation]
---

Diagnose k8s pod degradation before proposing any recovery.
"""


class RemediationTemplateSearchTests(unittest.TestCase):
    """SPEC-081 R-10: the search route is the contract seam the agent-platform
    template lookup depends on — ``q=<profile>&tag=remediation-plan`` returns
    exactly the published template, and its match summary carries the ordered
    ``remediation_plan`` (kind=knowledge, body-less, no flow authority)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "RestoreCheckout.md").write_text(DOC_TEMPLATE)
        (self.root / "PodDegradationTriage.md").write_text(DOC_PLAIN_TRIAGE)
        sources = json.dumps(
            [{"source_id": "recovery", "type": "local", "path": str(self.root)}]
        )
        self._patcher = patch.dict(
            os.environ,
            {
                "SKILLS_STORE_BACKEND": "memory",
                "SKILLS_SOURCES": sources,
                "SKILLS_QUERY_CLIENTS": QUERY_CLIENTS,
                "SKILLS_SYNC_INTERVAL_SECONDS": "3600",
            },
        )
        self._patcher.start()
        get_settings.cache_clear()
        self._client_cm = TestClient(create_app())
        self.client = self._client_cm.__enter__()
        self._wait_synced()

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)
        get_settings.cache_clear()
        self._patcher.stop()
        self._tmp.cleanup()

    def _wait_synced(self, expected: int = 2, timeout: float = 5.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            body = self.client.get("/api/v1/skills/status").json()
            for source in body["sources"]:
                if source["accepted"] >= expected or source["last_error"]:
                    return
            time.sleep(0.05)
        raise AssertionError("source did not sync in time")

    @property
    def auth(self) -> dict[str, str]:
        return {"authorization": _basic("tool-gateway", "tg-secret")}

    def test_profile_query_without_tag_matches_both_topics(self) -> None:
        # Baseline: the profile query alone reaches both the template and the
        # plain same-topic skill, so the tag filter below is what narrows it.
        response = self.client.get(
            "/api/v1/skills/search?q=k8s-pod-degradation&limit=5",
            headers=self.auth,
        )
        self.assertEqual(response.status_code, 200)
        ids = {m["skill_id"] for m in response.json()["matches"]}
        self.assertEqual(
            ids,
            {"recovery/restorecheckout", "recovery/poddegradationtriage"},
        )

    def test_tag_filter_returns_only_the_published_template(self) -> None:
        response = self.client.get(
            "/api/v1/skills/search"
            "?q=k8s-pod-degradation&tag=remediation-plan&limit=5",
            headers=self.auth,
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["total"], 1)
        (match,) = body["matches"]
        self.assertEqual(match["skill_id"], "recovery/restorecheckout")
        self.assertEqual(match["kind"], "knowledge")
        # The summary is body-less and carries no executable-flow authority ...
        self.assertNotIn("body", match)
        for absent in (
            "steps", "sub_skills", "web_target", "risk_class", "flow_intent",
        ):
            self.assertNotIn(absent, match)
        # ... and the ordered proposal template rides along verbatim, which is
        # exactly the shape the agent-platform lookup client validates.
        template = match["remediation_plan"]
        self.assertEqual(template["profile"], "k8s-pod-degradation")
        self.assertEqual(
            [s["tool_name"] for s in template["steps"]],
            ["k8s.delete_pod", "k8s.restart_deployment"],
        )
        for step in template["steps"]:
            self.assertEqual(
                step["arguments"], {"namespace": "default", "name": "checkout"}
            )
            self.assertTrue(step["intent"])
            self.assertEqual(step["expected_postcondition"], "Target is healthy")


# Shared fixture set for the route/CLI parity guard: every case exercises a
# frontmatter-contract rule so both code paths can answer identically.
PARITY_FIXTURES = {
    "valid.md": DOC_POD,
    "missing_frontmatter.md": "no frontmatter here",
    "unterminated.md": "---\ntitle: T\ndescription: D\nbody never closes\n",
    "not_yaml.md": "---\ntitle: [unclosed\n---\nbody\n",
    "not_mapping.md": "---\n- just\n- a list\n---\nbody\n",
    "unknown_key.md": "---\ntitle: T\ndescription: D\nauthor: alice\n---\nbody\n",
    "missing_title.md": "---\ndescription: only a description\n---\nbody\n",
    "long_title.md": f"---\ntitle: {'T' * 201}\ndescription: D\n---\nbody\n",
    "missing_description.md": "---\ntitle: Only Title\n---\nbody\n",
    "long_description.md": f"---\ntitle: T\ndescription: {'x' * 501}\n---\nbody\n",
    "bad_tag.md": "---\ntitle: T\ndescription: D\ntags: [ok, '']\n---\nbody\n",
    "too_many_tags.md": "---\ntitle: T\ndescription: D\n"
    f"tags: [{', '.join(f't{i}' for i in range(11))}]\n---\nbody\n",
    "oversize_body.md": f"---\ntitle: T\ndescription: D\n---\n{'x' * 70000}\n",
}


class ValidateParityTests(unittest.TestCase):
    """SPEC-044 R-2: the route and the CLI answer identically."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._patcher = patch.dict(
            os.environ,
            {
                "SKILLS_STORE_BACKEND": "memory",
                "SKILLS_SOURCES": "[]",
                "SKILLS_QUERY_CLIENTS": QUERY_CLIENTS,
                "SKILLS_SYNC_INTERVAL_SECONDS": "3600",
            },
        )
        self._patcher.start()
        get_settings.cache_clear()
        self._client_cm = TestClient(create_app())
        self.client = self._client_cm.__enter__()

    def tearDown(self) -> None:
        self._client_cm.__exit__(None, None, None)
        get_settings.cache_clear()
        self._patcher.stop()
        self._tmp.cleanup()

    def _cli_verdict(self, name: str, document: str) -> tuple[bool, str | None]:
        # The CLI path: python -m skills_hub.validate → ingest_directory.
        root = Path(self._tmp.name) / name[:-3]
        root.mkdir()
        (root / name).write_text(document, encoding="utf-8")
        result = ingest_directory(
            "local-check", root, "local", datetime.now(timezone.utc)
        )
        if result.rejections:
            self.assertEqual(len(result.rejections), 1)
            return False, result.rejections[0].reason
        self.assertEqual(len(result.records), 1)
        return True, None

    def test_route_and_cli_answer_identically(self) -> None:
        auth = {"authorization": _basic("tool-gateway", "tg-secret")}
        for name, document in PARITY_FIXTURES.items():
            with self.subTest(fixture=name):
                cli_valid, cli_reason = self._cli_verdict(name, document)
                response = self.client.post(
                    "/api/v1/skills/validate",
                    json={"document": document},
                    headers=auth,
                )
                self.assertEqual(response.status_code, 200)
                body = response.json()
                self.assertEqual(body["valid"], cli_valid, name)
                self.assertEqual(body.get("reason"), cli_reason, name)


if __name__ == "__main__":
    unittest.main()
