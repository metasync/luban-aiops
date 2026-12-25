"""SPEC-088 R-2/R-4: the deployed ansible-dev mock's check-mode path.

Loads the exact ConfigMap-mounted file
(``shared/platform-ops/gitops/runtime-profiles/ansible-dev/mock_ansible_mcp_server.py``)
and drives its real MCP tool handlers in-process — no HTTP, no live external
call. This proves the mock semantics the livecheck's check leg exercises on
the cluster: a check launch records a check job whose FIRST poll reaches a
terminal record carrying plan facts (per-task verdicts including at least one
``not_checkable``, summary counts, the ``check_mode: true`` marker), stdout
carries CHECK MODE markers, and the non-check launch path stays byte-identical
(the SPEC-086 delivered behavior — the R-4 regression pin).

Each test loads a fresh module instance so the mock's module-level job state
(``_JOBS`` / ``_JOB_IDS`` / ``_POLLED_JOBS``) never bleeds across tests.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import pathlib
import unittest

_MOCK_PATH = (
    pathlib.Path(__file__).resolve().parents[3]
    / "shared" / "platform-ops" / "gitops" / "runtime-profiles"
    / "ansible-dev" / "mock_ansible_mcp_server.py"
)


def _load_mock():
    spec = importlib.util.spec_from_file_location("ansible_dev_mock_under_test", _MOCK_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _call(server, name: str, arguments: dict) -> dict:
    """One in-process tool call; unwrap the text-JSON payload."""
    result = asyncio.run(server.call_tool(name, arguments))
    if result.is_error:
        return {"error": "tool_error", "text": result.content[0].text}
    if isinstance(result.structured_content, dict):
        return result.structured_content
    return json.loads(result.content[0].text)


class DevMockCheckModeTests(unittest.TestCase):
    """The check-mode launch → poll → terminal plan-facts contract."""

    def setUp(self) -> None:
        self.mock = _load_mock()
        self.server = self.mock.build_server()

    def _launch(self, check_mode: bool | None, template: str = "10") -> dict:
        args = {"job_template_id": template, "inventory": "demo",
                "extra_vars": {"target_host": "mock-host-01"}}
        if check_mode is not None:
            args["check_mode"] = check_mode
        return _call(self.server, "controller.job_templates_launch_create", args)

    def test_check_launch_returns_the_launch_fact_never_plan_facts(self) -> None:
        # Launch-and-return inherited (SPEC-086 R-2): the launch result is the
        # job-id fact only — plan facts arrive through the read poll.
        fact = self._launch(check_mode=True)
        self.assertEqual(fact["status"], "pending")
        self.assertIn("job_id", fact)
        self.assertNotIn("plan_facts", fact)
        self.assertNotEqual(fact["status"], "successful")

    def test_first_poll_carries_plan_facts_with_a_not_checkable_task(self) -> None:
        fact = self._launch(check_mode=True)
        job_id = str(fact["job_id"])
        job = _call(self.server, "controller.jobs_read", {"job_id": job_id})
        self.assertEqual(job["status"], "successful")  # the CHECK RUN completed
        self.assertIs(job["check_mode"], True)
        facts = job["plan_facts"]
        verdicts = [t["verdict"] for t in facts["tasks"]]
        # The honesty rule is machinery-proven: at least one not_checkable.
        self.assertIn("not_checkable", verdicts)
        self.assertIn("would_change", verdicts)
        self.assertEqual(set(verdicts), {"would_change", "ok", "skipped", "not_checkable"})
        counts = facts["counts"]
        for verdict, count in counts.items():
            self.assertEqual(count, verdicts.count(verdict))
        self.assertGreaterEqual(counts["not_checkable"], 1)
        # A second poll is stable — the terminal record does not drift.
        again = _call(self.server, "controller.jobs_read", {"job_id": job_id})
        self.assertEqual(again, job)

    def test_check_stdout_names_check_mode_and_reports_not_checkable(self) -> None:
        fact = self._launch(check_mode=True)
        job_id = str(fact["job_id"])
        # While pending there is no completed output (inherited behavior).
        pending = _call(self.server, "controller.jobs_stdout_retrieve", {"job_id": job_id})
        self.assertEqual(pending["stdout"], "")
        _call(self.server, "controller.jobs_read", {"job_id": job_id})
        out = _call(self.server, "controller.jobs_stdout_retrieve", {"job_id": job_id})
        stdout = out["stdout"]
        self.assertIn("CHECK MODE", stdout)
        self.assertIn("not_checkable", stdout)
        self.assertIn("NOT applied", stdout)
        # The recap reports changed=0 — a preview applies nothing.
        self.assertIn("changed=0", stdout)

    def test_non_check_launch_path_is_byte_identical(self) -> None:
        # SPEC-088 R-4: the delivered SPEC-086 pending → poll → terminal
        # behavior is untouched — no check_mode key, no plan_facts, failure
        # template still fails, stdout carries no CHECK MODE marker.
        for template, terminal in (("10", "successful"), ("11", "failed")):
            with self.subTest(template=template):
                fact = self._launch(check_mode=None, template=template)
                self.assertEqual(fact["status"], "pending")
                job_id = str(fact["job_id"])
                job = _call(self.server, "controller.jobs_read", {"job_id": job_id})
                self.assertEqual(job["status"], terminal)
                self.assertNotIn("check_mode", job)
                self.assertNotIn("plan_facts", job)
                out = _call(self.server, "controller.jobs_stdout_retrieve",
                            {"job_id": job_id})
                self.assertNotIn("CHECK MODE", out["stdout"])

    def test_check_job_is_recorded_with_the_marker_from_launch(self) -> None:
        # The marker rides the record from the launch itself, so a pending
        # check job is never mistaken for a real launch.
        fact = self._launch(check_mode=True)
        job = self.mock._JOBS[str(fact["job_id"])]
        self.assertIs(job["check_mode"], True)
        self.assertEqual(job["status"], "pending")


if __name__ == "__main__":
    unittest.main()