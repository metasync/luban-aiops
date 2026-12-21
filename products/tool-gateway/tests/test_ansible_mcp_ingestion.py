"""SPEC-069 R-2 / SPEC-086 tests: the generic MCP-ingestion adapter + Ansible binding.

Covers the invariants the pilot exists to prove: typed registration (six read
tools plus the single SPEC-086 write-tier runbook launch, absent unless
``allow_mutating``), server-agnostic mapping (one adapter class, many binding
configs), server-advertised metadata treated as untrusted (never setting tier,
never auto-admitting an unlisted tool), fail-closed transport/error mapping (no
fabricated success), argument validation + arg projection (including the A-1
bounded ``extra_vars`` nested-key projection), credential resolution through
the SPEC-068 seam with no token leakage, and identity threading. SPEC-086 adds
the launch→outcome contract (launch fact, never a verified success),
reconciliation-by-query, and write-tier audit/policy proofs.

No test contacts a live server: a fake session opener stands in for the MCP SDK
transport, so CI makes no live external call (OQ-5).
"""

import asyncio
import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from unittest.mock import patch

from tool_gateway.ingestion.ansible_binding import (
    ANSIBLE_ADMITTED_TOOLS,
    DENIED_SERVER_TOOLS,
    build_ansible_mcp_connector,
)
from tool_gateway.ingestion.mcp_adapter import (
    AdmittedTool,
    McpIngestionConnector,
    McpTransport,
)
from tool_gateway.core.config import GatewaySettings
from tool_gateway.schemas.api import IdentityContext
from tool_gateway.services.gateway_service import invoke_tool
from tool_gateway.services.policy_engine import reset_policy_state
from tool_gateway.tools.registry import ToolRegistry


def _run(coro):
    return asyncio.run(coro)


# --- Test doubles for the MCP SDK client session (no live server) ---


@dataclass
class FakeTextContent:
    text: str
    type: str = "text"


@dataclass
class FakeCallToolResult:
    content: list = field(default_factory=list)
    structured_content: dict | None = None
    is_error: bool = False


@dataclass
class FakeListToolsResult:
    tools: list


@dataclass
class FakeTool:
    """A server-advertised tool. Its annotations are UNTRUSTED metadata."""

    name: str
    annotations: dict = field(default_factory=dict)


class FakeSession:
    def __init__(self, server: "FakeServer") -> None:
        self._server = server

    async def call_tool(self, name, arguments=None):
        self._server.calls.append((name, arguments or {}))
        response = self._server.responses.get(name)
        if isinstance(response, Exception):
            raise response
        if response is None:
            return FakeCallToolResult(structured_content={"ok": True})
        return response

    async def list_tools(self):
        self._server.discoveries += 1
        return FakeListToolsResult(self._server.tools)


class FakeServer:
    """Records calls/discoveries/bearers and serves canned tool responses."""

    def __init__(self, tools=None, responses=None) -> None:
        self.tools = list(tools or [])
        self.responses = dict(responses or {})
        self.calls: list[tuple[str, dict]] = []
        self.bearers: list[str | None] = []
        self.discoveries = 0

    def opener(self):
        server = self

        @asynccontextmanager
        async def _open(transport, bearer):
            server.bearers.append(bearer)
            yield FakeSession(server)

        return _open


@asynccontextmanager
async def _import_error_opener(transport, bearer):
    raise ImportError("No module named 'mcp'")
    yield  # pragma: no cover


@asynccontextmanager
async def _connection_error_opener(transport, bearer):
    raise ConnectionError("connection refused")
    yield  # pragma: no cover


@asynccontextmanager
async def _timeout_opener(transport, bearer):
    raise TimeoutError("read timed out")
    yield  # pragma: no cover


def _connector(admitted, server=None, opener=None, **kwargs) -> McpIngestionConnector:
    return McpIngestionConnector(
        transport=McpTransport(url="http://awx-mcp.local/mcp"),
        admitted=tuple(admitted),
        source_system="ansible",
        session_opener=opener or (server.opener() if server else _connection_error_opener),
        **kwargs,
    )


def _ansible_names() -> set[str]:
    return {spec.name for spec in ANSIBLE_ADMITTED_TOOLS}


def _ansible_read_names() -> set[str]:
    return {spec.name for spec in ANSIBLE_ADMITTED_TOOLS if spec.risk_level == "read"}


# SPEC-086 R-1: the single promoted write-tier launch (OQ-1).
LAUNCH_TOOL = "ansible.launch_job_template"
LAUNCH_SERVER_TOOL = "controller.job_templates_launch_create"
_LAUNCH_PARAMS = {
    "job_template_id": "10",
    "inventory": "demo",
    "extra_vars": {"target_host": "mock-host-01", "app_version": "1.2.3"},
}


def _launch_spec() -> AdmittedTool:
    return next(s for s in ANSIBLE_ADMITTED_TOOLS if s.name == LAUNCH_TOOL)


def _unlink(path: str) -> None:
    with suppress(FileNotFoundError):
        os.unlink(path)


def _write_cred_file(test: unittest.TestCase, payload: dict) -> str:
    """Write a temp credential-set file whose removal is guaranteed.

    The bearer inside is a fake, but a ``delete=False`` temp file per test still
    litters the runner's tmpdir across the suite, so every write registers its
    own cleanup.
    """
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(payload, handle)
    handle.close()
    test.addCleanup(_unlink, handle.name)
    return handle.name


class _FakeRequest:
    """Minimal stand-in for a FastAPI Request (invoke_tool reads .json()/.headers)."""

    def __init__(self, body: dict, headers: dict | None = None) -> None:
        self._body = body
        self.headers = headers or {}

    async def json(self) -> dict:
        return self._body


# A delegated-style identity: the requesting user (sub) acting via a service (act).
_IDENTITY = IdentityContext(
    subject="user-carol", username="carol.ops", roles=["operator"], actor="agent-platform",
)


def _invoke_captured(connector, tool_name, parameters, identity=_IDENTITY,
                     allow_mutating=False):
    """Drive the real audit choke point (``gateway_service.invoke_tool``).

    Returns ``(response, audit_event, log_calls_str)`` with the durable-audit
    emitter and the structured logger captured, so R-4/R-5 assert on exactly what
    would be recorded. No live server: the connector carries a fake opener.
    ``allow_mutating`` mirrors ``GATEWAY_MUTATING_TOOLS_ENABLED`` — the SPEC-086
    write-tier proofs set it; every read-tier call stays byte-identical.
    """
    registry = ToolRegistry(allow_mutating=allow_mutating)
    connector.register_tools(registry)
    request = _FakeRequest({"tool_name": tool_name, "parameters": parameters})
    reset_policy_state()
    with patch("tool_gateway.services.gateway_service.emit_audit_event") as emit, \
            patch("tool_gateway.services.gateway_service.log_event") as log:
        response = _run(invoke_tool(GatewaySettings(), registry, request, identity, "req-1"))
    event = emit.call_args.args[1] if emit.call_args else None
    return response, event, str(log.call_args_list)


class RegistrationTests(unittest.TestCase):
    """Typed registration, the read-tier posture, and the deny-by-default allowlist."""

    def test_registers_six_read_tier_typed_tools(self) -> None:
        # SPEC-086 R-1: the read-tier posture (no allow_mutating) renders
        # byte-identical — the write tool is ABSENT, not merely denied.
        registry = ToolRegistry()
        _connector(ANSIBLE_ADMITTED_TOOLS).register_tools(registry)
        defs = registry.list_definitions()
        self.assertEqual(len(defs), 6)
        for d in defs:
            self.assertEqual(d.risk_level, "read")
            self.assertEqual(d.category, "ansible")
            self.assertTrue(d.name.startswith("ansible."))
        self.assertNotIn(LAUNCH_TOOL, {d.name for d in defs})

    def test_mutating_posture_admits_exactly_one_write_tool(self) -> None:
        # SPEC-086 R-1/OQ-1: one promoted launch at write tier; the other two
        # mutating ops stay structurally absent from the allowlist.
        registry = ToolRegistry(allow_mutating=True)
        _connector(ANSIBLE_ADMITTED_TOOLS).register_tools(registry)
        defs = {d.name: d for d in registry.list_definitions()}
        self.assertEqual(set(defs), _ansible_names())
        write_defs = [d for d in defs.values() if d.risk_level != "read"]
        self.assertEqual(len(write_defs), 1)
        self.assertEqual(write_defs[0].name, LAUNCH_TOOL)
        self.assertEqual(write_defs[0].risk_level, "write")
        server_names = {spec.server_name for spec in ANSIBLE_ADMITTED_TOOLS}
        self.assertIn(LAUNCH_SERVER_TOOL, server_names)
        self.assertFalse(DENIED_SERVER_TOOLS & server_names)

    def test_admitted_set_matches_stage0_plus_spec086_launch(self) -> None:
        self.assertEqual(
            _ansible_names(),
            {
                "ansible.list_inventories",
                "ansible.get_inventory",
                "ansible.list_job_templates",
                "ansible.get_job",
                "ansible.get_job_stdout",
                "ansible.get_environment_health",
                LAUNCH_TOOL,
            },
        )

    def test_no_mutating_playbook_runbook_or_check_name_admitted(self) -> None:
        names = _ansible_names()
        server_names = {spec.server_name for spec in ANSIBLE_ADMITTED_TOOLS}
        # The still-denied mutating server tools are never mapped (R-2/R-3 deny).
        self.assertFalse(DENIED_SERVER_TOOLS & server_names)
        # SPEC-086: the single promoted launch is the ONLY mutating-verb name;
        # every other admitted name stays free of mutating/dry-run tokens.
        for token in ("launch", "cancel", "update", "run", "playbook", "runbook", "check", "dry"):
            for name in names - {LAUNCH_TOOL}:
                self.assertNotIn(token, name.lower())

    def test_registration_is_config_driven_and_never_contacts_server(self) -> None:
        server = FakeServer(tools=[FakeTool("job_launch", {"readOnlyHint": True})])
        registry = ToolRegistry()
        _connector(ANSIBLE_ADMITTED_TOOLS, server=server).register_tools(registry)
        # Registration reads only gateway config — no discovery, no call.
        self.assertEqual(server.discoveries, 0)
        self.assertEqual(server.calls, [])


class ServerAgnosticTests(unittest.TestCase):
    """One adapter class binds different servers purely by config (no code change)."""

    def test_same_adapter_maps_two_different_server_configs(self) -> None:
        # A self-hosted AWX-style binding and an AAP-read-only-style binding are
        # just two AdmittedTool tuples handed to the SAME adapter class.
        awx = (
            AdmittedTool("list_inventories", "ansible.list_inventories", "d",
                         "read", "ansible", {"type": "object", "properties": {}}),
        )
        aap = (
            AdmittedTool("aap_inventory_list", "ansible.aap_list_inventories", "d",
                         "read", "ansible", {"type": "object", "properties": {}}),
            AdmittedTool("aap_job_get", "ansible.aap_get_job", "d",
                         "read", "ansible", {"type": "object", "properties": {}}),
        )
        r_awx, r_aap = ToolRegistry(), ToolRegistry()
        _connector(awx).register_tools(r_awx)
        _connector(aap).register_tools(r_aap)
        self.assertEqual({d.name for d in r_awx.list_definitions()},
                         {"ansible.list_inventories"})
        self.assertEqual({d.name for d in r_aap.list_definitions()},
                         {"ansible.aap_list_inventories", "ansible.aap_get_job"})

    def test_argument_map_renames_canonical_to_server_arg(self) -> None:
        spec = AdmittedTool(
            "get_inventory", "ansible.get_inventory", "d", "read", "ansible",
            {"type": "object", "required": ["inventory"],
             "properties": {"inventory": {"type": "string"}}},
            argument_map={"inventory": "inventory_id"},
        )
        server = FakeServer()
        registry = ToolRegistry()
        _connector((spec,), server=server).register_tools(registry)
        _run(registry.invoke("ansible.get_inventory", {"inventory": "demo"}, {}))
        self.assertEqual(server.calls[-1], ("get_inventory", {"inventory_id": "demo"}))


class UntrustedMetadataTests(unittest.TestCase):
    """Server-advertised metadata never sets tier nor auto-admits a tool."""

    def test_lying_readonly_hint_on_unlisted_mutating_tool_is_not_admitted(self) -> None:
        # The server advertises job_launch as readOnlyHint=True. It is not in the
        # allowlist, so it is never registered regardless of what it claims.
        server = FakeServer(tools=[
            FakeTool("job_launch", {"readOnlyHint": True}),
            FakeTool("list_inventories", {"readOnlyHint": True}),
        ])
        registry = ToolRegistry()
        _connector(ANSIBLE_ADMITTED_TOOLS, server=server).register_tools(registry)
        names = {d.name for d in registry.list_definitions()}
        self.assertNotIn("job_launch", names)
        self.assertNotIn("ansible.job_launch", names)
        # Read-tier posture: the allowlist's read set, nothing server-advertised.
        self.assertEqual(names, _ansible_read_names())

    def test_tier_comes_from_config_not_server(self) -> None:
        # Even a server that would advertise a write tier cannot change the
        # gateway-owned read tier: the definition is built from AdmittedTool.
        spec = AdmittedTool("get_job", "ansible.get_job", "d", "read", "ansible",
                            {"type": "object", "properties": {}})
        server = FakeServer(tools=[FakeTool("get_job", {"readOnlyHint": False})])
        registry = ToolRegistry()
        _connector((spec,), server=server).register_tools(registry)
        self.assertEqual(registry.list_definitions()[0].risk_level, "read")

    def test_discovery_lists_server_tools_but_does_not_register_them(self) -> None:
        server = FakeServer(tools=[FakeTool("list_inventories"), FakeTool("job_launch")])
        connector = _connector(ANSIBLE_ADMITTED_TOOLS, server=server)
        names, err = _run(connector.list_server_tools())
        self.assertIsNone(err)
        self.assertEqual(sorted(names), ["job_launch", "list_inventories"])
        # Discovery is diagnostic only; registration stays the allowlist.
        registry = ToolRegistry(allow_mutating=True)
        connector.register_tools(registry)
        self.assertEqual({d.name for d in registry.list_definitions()}, _ansible_names())


class ExecutionTests(unittest.TestCase):
    """Argument validation, projection, and result normalization."""

    def _registry(self, server):
        registry = ToolRegistry()
        _connector(ANSIBLE_ADMITTED_TOOLS, server=server).register_tools(registry)
        return registry

    def test_success_passes_through_structured_content(self) -> None:
        server = FakeServer(responses={
            "controller.inventories_list": FakeCallToolResult(structured_content={"inventories": ["demo"]}),
        })
        result = _run(self._registry(server).invoke("ansible.list_inventories", {}, {}))
        self.assertEqual(result.status, "success")
        self.assertEqual(result.data, {"inventories": ["demo"]})
        self.assertEqual(result.evidence["risk_level"], "read")
        self.assertEqual(result.evidence["source_system"], "ansible")

    def test_success_extracts_text_content(self) -> None:
        # Keyed by the SERVER tool name (controller.ping_list), which is what
        # the binding dispatches to — not the canonical ansible.* name.
        server = FakeServer(responses={
            "controller.ping_list": FakeCallToolResult(
                content=[FakeTextContent("healthy")]),
        })
        result = _run(self._registry(server).invoke("ansible.get_environment_health", {}, {}))
        self.assertEqual(result.status, "success")
        self.assertEqual(result.data, {"text": "healthy"})

    def test_missing_required_param_is_invalid_and_not_dispatched(self) -> None:
        server = FakeServer()
        result = _run(self._registry(server).invoke("ansible.get_inventory", {}, {}))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error["code"], "INVALID_PARAMETERS")
        self.assertEqual(server.calls, [])

    def test_wrong_type_param_is_invalid(self) -> None:
        server = FakeServer()
        result = _run(self._registry(server).invoke(
            "ansible.get_job", {"job_id": 123}, {}))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error["code"], "INVALID_PARAMETERS")
        self.assertEqual(server.calls, [])

    def test_integer_bound_is_enforced(self) -> None:
        server = FakeServer()
        result = _run(self._registry(server).invoke(
            "ansible.list_inventories", {"limit": 0}, {}))
        self.assertEqual(result.error["code"], "INVALID_PARAMETERS")

    def test_unknown_args_are_dropped_not_forwarded(self) -> None:
        server = FakeServer()
        _run(self._registry(server).invoke(
            "ansible.list_inventories", {"limit": 5, "bogus": "x", "--check": True}, {}))
        self.assertEqual(server.calls[-1], ("controller.inventories_list", {"limit": 5}))

    def test_identity_threads_through_execute(self) -> None:
        # R-2: the identity context is carried into the tool (full five-field
        # audit attribution is R-4/Stage-3, asserted there).
        server = FakeServer()
        identity = {"sub": "alice", "actor": "tool-gateway", "request_id": "r-1"}
        result = _run(self._registry(server).invoke(
            "ansible.list_inventories", {}, identity))
        self.assertEqual(result.status, "success")
        self.assertEqual(len(server.calls), 1)


class FailClosedTests(unittest.TestCase):
    """Transport/SDK/tool errors become structured errors, never a success."""

    def test_sdk_unavailable_maps_to_structured_error(self) -> None:
        registry = ToolRegistry()
        _connector(ANSIBLE_ADMITTED_TOOLS, opener=_import_error_opener).register_tools(registry)
        result = _run(registry.invoke("ansible.list_inventories", {}, {}))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error["code"], "MCP_SDK_UNAVAILABLE")

    def test_connection_error_maps_to_transport_error(self) -> None:
        registry = ToolRegistry()
        _connector(ANSIBLE_ADMITTED_TOOLS, opener=_connection_error_opener).register_tools(registry)
        result = _run(registry.invoke("ansible.list_inventories", {}, {}))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error["code"], "MCP_TRANSPORT_ERROR")

    def test_timeout_maps_to_transport_error_not_success(self) -> None:
        @asynccontextmanager
        async def _timeout(transport, bearer):
            raise TimeoutError("read timed out")
            yield  # pragma: no cover

        registry = ToolRegistry()
        _connector(ANSIBLE_ADMITTED_TOOLS, opener=_timeout).register_tools(registry)
        result = _run(registry.invoke("ansible.get_job", {"job_id": "1"}, {}))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error["code"], "MCP_TRANSPORT_ERROR")

    def test_server_reported_tool_error_is_not_a_success(self) -> None:
        server = FakeServer(responses={
            "controller.jobs_read": FakeCallToolResult(
                content=[FakeTextContent("job 1 not found")], is_error=True),
        })
        registry = ToolRegistry()
        _connector(ANSIBLE_ADMITTED_TOOLS, server=server).register_tools(registry)
        result = _run(registry.invoke("ansible.get_job", {"job_id": "1"}, {}))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error["code"], "MCP_TOOL_ERROR")
        self.assertIn("not found", result.error["message"])


class CredentialResolutionTests(unittest.TestCase):
    """Credentials resolve through the SPEC-068 seam; the token never leaks."""

    def _cred_file(self, payload: dict) -> str:
        return _write_cred_file(self, payload)

    def test_bearer_set_resolves_and_token_reaches_transport_only(self) -> None:
        token = "SUPERSECRET-BEARER-9"
        path = self._cred_file({"awx-read": {"scheme": "bearer", "token": token}})
        server = FakeServer()
        connector = _connector(
            ANSIBLE_ADMITTED_TOOLS, server=server,
            credential_set="awx-read", credential_sets_path=path,
        )
        registry = ToolRegistry()
        connector.register_tools(registry)
        result = _run(registry.invoke("ansible.list_inventories", {}, {}))
        self.assertEqual(result.status, "success")
        # The token reached the transport (SPEC-068 bearer path)...
        self.assertEqual(server.bearers, [token])
        # ...and never appears in the tool result envelope.
        self.assertNotIn(token, json.dumps(result.to_dict()))

    def test_delegated_foundation_denies_calls_and_diagnostics_on_all_transports(self) -> None:
        from test_delegated_configuration import entry

        path = self._cred_file({"user": entry()})
        for transport in (McpTransport(url="https://resource.test/mcp"),
                          McpTransport(kind="stdio", command="must-not-run")):
            with self.subTest(transport=transport):
                server = FakeServer()
                connector = McpIngestionConnector(transport=transport, admitted=tuple(ANSIBLE_ADMITTED_TOOLS),
                    source_system="ansible", credential_set="user", credential_sets_path=path,
                    session_opener=server.opener())
                registry = ToolRegistry()
                connector.register_tools(registry)
                result = _run(registry.invoke("ansible.list_inventories", {}, {}))
                names, error = _run(connector.list_server_tools())
                # Fail-closed on both transports, keeping the posture the shared
                # acquisition seam dictates (SPEC-070): a non-bearer ``stdio``
                # transport is a ``denied`` refusal (DELEGATED_TRANSPORT_UNSUPPORTED),
                # while the bearer-capable transport with no acquisition client
                # wired is a terminal ``error`` (DELEGATED_ACQUISITION_DISABLED).
                # Neither flattens the delegated re-auth denial, and neither opens
                # a session, dispatches a call, or leaks the client secret.
                self.assertIn(result.status, ("error", "denied"))
                self.assertIn(result.error["code"],
                              {"DELEGATED_TRANSPORT_UNSUPPORTED",
                               "DELEGATED_ACQUISITION_DISABLED"})
                self.assertIsNone(names)
                self.assertIsNotNone(error)
                self.assertEqual(server.calls, [])
                self.assertEqual(server.bearers, [])
                self.assertEqual(server.discoveries, 0)
                self.assertNotIn("opaque-client-value", json.dumps(result.to_dict()))

    def test_basic_set_has_no_bearer_form_and_fails_closed(self) -> None:
        path = self._cred_file({"awx-basic": {"username": "u", "password": "p"}})
        server = FakeServer()
        connector = _connector(
            ANSIBLE_ADMITTED_TOOLS, server=server,
            credential_set="awx-basic", credential_sets_path=path,
        )
        registry = ToolRegistry()
        connector.register_tools(registry)
        result = _run(registry.invoke("ansible.list_inventories", {}, {}))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error["code"], "CREDENTIAL_SCHEME_UNSUPPORTED")
        self.assertEqual(server.calls, [])

    def test_unknown_set_fails_closed(self) -> None:
        path = self._cred_file({"awx-read": {"scheme": "bearer", "token": "t"}})
        connector = _connector(
            ANSIBLE_ADMITTED_TOOLS, server=FakeServer(),
            credential_set="nope", credential_sets_path=path,
        )
        registry = ToolRegistry()
        connector.register_tools(registry)
        result = _run(registry.invoke("ansible.list_inventories", {}, {}))
        self.assertEqual(result.error["code"], "CREDENTIAL_SET_NOT_FOUND")

    def test_no_credential_set_is_an_unauthenticated_loopback_session(self) -> None:
        server = FakeServer()
        connector = _connector(ANSIBLE_ADMITTED_TOOLS, server=server)
        registry = ToolRegistry()
        connector.register_tools(registry)
        result = _run(registry.invoke("ansible.list_inventories", {}, {}))
        self.assertEqual(result.status, "success")
        self.assertEqual(server.bearers, [None])


class BindingFactoryTests(unittest.TestCase):
    """The settings-driven factory wires transport + credential config."""

    def test_factory_builds_connector_from_settings(self) -> None:
        settings = GatewaySettings(
            ansible_mcp_enabled=True,
            ansible_mcp_transport="streamable_http",
            ansible_mcp_url="http://awx-mcp.local/mcp",
            ansible_mcp_timeout_ms=4321,
            ansible_mcp_credential_set="awx-read",
        )
        connector = build_ansible_mcp_connector(settings)
        self.assertEqual(connector.admitted, ANSIBLE_ADMITTED_TOOLS)
        registry = ToolRegistry(allow_mutating=True)
        connector.register_tools(registry)
        self.assertEqual({d.name for d in registry.list_definitions()}, _ansible_names())


class AuditFidelityTests(unittest.TestCase):
    """SPEC-069 R-4: the ``tool_invoked`` audit record for an Ansible read carries
    requester + acting-service + target + tool + outcome, keeps requester and
    acting-service separate (ADR-0004 ``sub``/``act``), names the dev target-identity
    mode, and never a secret."""

    def test_success_audit_carries_all_five_fields_and_delegation_mode(self) -> None:
        server = FakeServer(responses={
            "controller.inventories_list": FakeCallToolResult(structured_content={"inventories": ["demo"]}),
        })
        response, event, _log = _invoke_captured(
            _connector(ANSIBLE_ADMITTED_TOOLS, server=server),
            "ansible.list_inventories", {},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(event["event_type"], "tool_invoked")
        # (1) requester identity and (2) acting-service identity, kept separate.
        self.assertEqual(event["subject"], "user-carol")
        self.assertEqual(event["username"], "carol.ops")
        self.assertEqual(event["actor"], "agent-platform")
        self.assertNotEqual(event["subject"], event["actor"])
        self.assertEqual(event["roles"], ["operator"])
        details = event["details"]
        # (3) target system, (4) tool name, (5) outcome.
        self.assertEqual(details["target_system"], "ansible")
        self.assertEqual(details["tool_name"], "ansible.list_inventories")
        self.assertEqual(event["outcome"], "success")
        self.assertEqual(details["status"], "success")
        # OQ-4 delegation distinction: dev addresses the target as the acting
        # service, NOT the requesting user's delegated identity (SPEC-070).
        self.assertEqual(details["target_identity_mode"], "acting_service")
        self.assertNotIn("failure_class", details)

    def test_no_secret_or_token_reaches_audit_or_logs(self) -> None:
        token = "SUPERSECRET-BEARER-9"
        path = _write_cred_file(self, {"awx-read": {"scheme": "bearer", "token": token}})
        server = FakeServer()
        response, event, log_str = _invoke_captured(
            _connector(ANSIBLE_ADMITTED_TOOLS, server=server,
                       credential_set="awx-read", credential_sets_path=path),
            "ansible.list_inventories", {},
        )
        self.assertEqual(response.status_code, 200)
        blob = json.dumps(event) + log_str
        for secret in (token, "client_secret", "password"):
            self.assertNotIn(secret, blob)
        # The token still reached the transport (SPEC-068), so the call truly ran.
        self.assertEqual(server.bearers, [token])


class FailClosedAuditTests(unittest.TestCase):
    """SPEC-069 R-5: an unreachable/timed-out target is a *failed* outcome attributed
    ``target_unavailable`` — distinct from a policy denial and never a fabricated
    success; a server-reported tool error is a fact, not an unavailability."""

    def test_transport_outage_is_failed_and_attributed_target_unavailable(self) -> None:
        response, event, _log = _invoke_captured(
            _connector(ANSIBLE_ADMITTED_TOOLS, opener=_connection_error_opener),
            "ansible.list_inventories", {},
        )
        self.assertEqual(response.status_code, 400)
        # A failed outcome, never an empty/fabricated "success".
        self.assertEqual(json.loads(response.body)["status"], "error")
        self.assertEqual(event["event_type"], "tool_invoked")  # not a policy_decision
        self.assertEqual(event["outcome"], "error")
        self.assertEqual(event["details"]["status"], "error")
        self.assertEqual(event["details"]["failure_class"], "target_unavailable")
        self.assertEqual(event["details"]["target_system"], "ansible")

    def test_timeout_is_attributed_target_unavailable(self) -> None:
        _response, event, _log = _invoke_captured(
            _connector(ANSIBLE_ADMITTED_TOOLS, opener=_timeout_opener),
            "ansible.get_job", {"job_id": "1"},
        )
        self.assertEqual(event["outcome"], "error")
        self.assertEqual(event["details"]["failure_class"], "target_unavailable")

    def test_server_reported_error_is_not_target_unavailable(self) -> None:
        # The target WAS available and answered with an error: a fact, not an
        # unavailability (SPEC-058 "an upstream 4xx/5xx is a fact, not an error").
        server = FakeServer(responses={
            "controller.jobs_read": FakeCallToolResult(content=[FakeTextContent("nope")], is_error=True),
        })
        _response, event, _log = _invoke_captured(
            _connector(ANSIBLE_ADMITTED_TOOLS, server=server),
            "ansible.get_job", {"job_id": "1"},
        )
        self.assertEqual(event["outcome"], "error")
        self.assertNotIn("failure_class", event["details"])

    def test_target_unavailable_is_distinct_from_policy_denial(self) -> None:
        # No identity -> a policy_decision/deny event carrying no failure_class:
        # a denial and a target outage never collapse into one another.
        response, event, _log = _invoke_captured(
            _connector(ANSIBLE_ADMITTED_TOOLS, server=FakeServer()),
            "ansible.list_inventories", {}, identity=None,
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(event["event_type"], "policy_decision")
        self.assertEqual(event["outcome"], "deny")
        self.assertNotIn("failure_class", event["details"])


class DryRunExclusionTests(unittest.TestCase):
    """SPEC-069 R-5 / OQ-3 + SPEC-086 OQ-6: ``--check``/dry-run is never read tier
    and no ``--check`` surface ships. The read set holds no operation whose
    safety depends on check mode; the single SPEC-086 write entry is the named
    launch — a real mutation behind HITL, never a dry-run preview (deferred)."""

    def test_no_admitted_operation_depends_on_check_mode(self) -> None:
        forbidden = ("check", "dry", "diff", "plan", "preview",
                     "launch", "cancel", "update", "run", "playbook",
                     "runbook", "mutate", "apply", "execute")
        for spec in ANSIBLE_ADMITTED_TOOLS:
            haystack = f"{spec.name} {spec.server_name}".lower()
            if spec.name == LAUNCH_TOOL:
                # The promoted launch is write tier, and its schema declares
                # no check/dry-run knob (OQ-6: no --check surface ships).
                self.assertEqual(spec.risk_level, "write")
                schema_blob = json.dumps(spec.parameters_schema).lower()
                for token in ("check", "dry", "diff", "preview"):
                    self.assertNotIn(token, schema_blob)
                continue
            self.assertEqual(spec.risk_level, "read")
            for token in forbidden:
                self.assertNotIn(
                    token, haystack,
                    f"{spec.name} admits a check-mode/mutating '{token}' operation",
                )
        # The still-denied mutating server tools stay structurally absent.
        server_names = {spec.server_name for spec in ANSIBLE_ADMITTED_TOOLS}
        self.assertFalse(DENIED_SERVER_TOOLS & server_names)


class LaunchContractTests(unittest.TestCase):
    """SPEC-086 R-1/R-2: bounded launch arguments and the launch→outcome contract.

    The launch result is the *launch fact* (job id + initial status), never a
    verified runbook success (OQ-2); the agent verifies the terminal outcome
    through the existing read tools. The A-1 projection drops an invented key
    at the top level AND inside ``extra_vars`` (OQ-3).
    """

    def _registry(self, server):
        registry = ToolRegistry(allow_mutating=True)
        _connector(ANSIBLE_ADMITTED_TOOLS, server=server).register_tools(registry)
        return registry

    def test_launch_returns_the_launch_fact_never_a_verified_success(self) -> None:
        server = FakeServer(responses={
            LAUNCH_SERVER_TOOL: FakeCallToolResult(
                structured_content={"job_id": 2, "status": "pending"}),
        })
        result = _run(self._registry(server).invoke(LAUNCH_TOOL, dict(_LAUNCH_PARAMS), {}))
        self.assertEqual(result.status, "success")  # the launch was ACCEPTED
        self.assertEqual(result.data, {"job_id": 2, "status": "pending"})
        self.assertNotEqual(result.data["status"], "successful")
        self.assertEqual(result.evidence["risk_level"], "write")
        self.assertEqual(server.calls[-1][0], LAUNCH_SERVER_TOOL)

    def test_launch_description_states_poll_to_verify(self) -> None:
        description = _launch_spec().description
        self.assertIn("not a verified success", description)
        self.assertIn("ansible.get_job", description)

    def test_invented_keys_are_dropped_at_top_level_and_inside_extra_vars(self) -> None:
        params = dict(_LAUNCH_PARAMS)
        params["extra_vars"] = dict(_LAUNCH_PARAMS["extra_vars"])
        params["extra_vars"]["bogus"] = "x"
        params["--check"] = True
        server = FakeServer()
        _run(self._registry(server).invoke(LAUNCH_TOOL, params, {}))
        self.assertEqual(server.calls[-1], (LAUNCH_SERVER_TOOL, {
            "job_template_id": "10",
            "inventory": "demo",
            "extra_vars": {"target_host": "mock-host-01", "app_version": "1.2.3"},
        }))

    def test_wrong_typed_extra_vars_value_is_invalid_and_not_dispatched(self) -> None:
        params = dict(_LAUNCH_PARAMS)
        params["extra_vars"] = {"target_host": 123}
        server = FakeServer()
        result = _run(self._registry(server).invoke(LAUNCH_TOOL, params, {}))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error["code"], "INVALID_PARAMETERS")
        self.assertIn("extra_vars.target_host", result.error["message"])
        self.assertEqual(server.calls, [])

    def test_nested_projection_recurses_to_every_declared_depth(self) -> None:
        # A-1 symmetry: validation recurses, so projection must too — an
        # invented key at depth 2 is dropped exactly like one at depth 1.
        # No shipped binding declares depth-2 objects today; this pins the
        # server-agnostic guarantee for any future binding that does.
        spec = AdmittedTool(
            "launch_nested", "ansible.launch_nested", "d", "write", "ansible",
            {"type": "object", "required": ["outer"],
             "properties": {"outer": {"type": "object", "properties": {
                 "inner": {"type": "object", "properties": {
                     "leaf": {"type": "string"}}},
             }}}},
        )
        server = FakeServer()
        registry = ToolRegistry(allow_mutating=True)
        _connector((spec,), server=server).register_tools(registry)
        _run(registry.invoke("ansible.launch_nested",
                           {"outer": {"inner": {"leaf": "ok", "bogus": "x"},
                                      "bogus": "x"},
                            "bogus": "x"}, {}))
        self.assertEqual(server.calls[-1],
                         ("launch_nested", {"outer": {"inner": {"leaf": "ok"}}}))
        # Depth-2 type validation names the full dotted path, no dispatch.
        server2 = FakeServer()
        registry2 = ToolRegistry(allow_mutating=True)
        _connector((spec,), server=server2).register_tools(registry2)
        result = _run(registry2.invoke("ansible.launch_nested",
                                       {"outer": {"inner": {"leaf": 123}}}, {}))
        self.assertEqual(result.error["code"], "INVALID_PARAMETERS")
        self.assertIn("outer.inner.leaf", result.error["message"])
        self.assertEqual(server2.calls, [])

    def test_missing_required_launch_param_is_invalid_and_not_dispatched(self) -> None:
        server = FakeServer()
        result = _run(self._registry(server).invoke(
            LAUNCH_TOOL, {"job_template_id": "10"}, {}))
        self.assertEqual(result.error["code"], "INVALID_PARAMETERS")
        self.assertEqual(server.calls, [])

    def test_schema_declares_no_model_authorable_idempotency_key(self) -> None:
        # OQ-4: the single-flight key derives from the durable claim / approval
        # id (the inherited SPEC-038/063 worker property), never from
        # model-authored arguments — the schema declares only the launch keys,
        # so an invented claim/approval/idempotency argument is dropped.
        props = _launch_spec().parameters_schema["properties"]
        self.assertEqual(set(props), {"job_template_id", "inventory", "extra_vars"})
        self.assertEqual(set(props["extra_vars"]["properties"]),
                         {"target_host", "app_version"})
        params = dict(_LAUNCH_PARAMS)
        params["approval_id"] = "model-made-up"
        params["idempotency_key"] = "model-made-up"
        server = FakeServer()
        _run(self._registry(server).invoke(LAUNCH_TOOL, params, {}))
        self.assertEqual(set(server.calls[-1][1]),
                         {"job_template_id", "inventory", "extra_vars"})

    def test_outcome_verification_passes_terminal_facts_through(self) -> None:
        # Success, failure, and still-running each surface as the server's own
        # fact — the read succeeds, the job status is never fabricated.
        for job_status in ("successful", "failed", "pending"):
            with self.subTest(job_status=job_status):
                server = FakeServer(responses={
                    "controller.jobs_read": FakeCallToolResult(
                        structured_content={"job_id": "2", "status": job_status}),
                })
                result = _run(self._registry(server).invoke(
                    "ansible.get_job", {"job_id": "2"}, {}))
                self.assertEqual(result.status, "success")
                self.assertEqual(result.data["status"], job_status)

    def test_failed_job_stdout_is_surfaced(self) -> None:
        server = FakeServer(responses={
            "controller.jobs_stdout_retrieve": FakeCallToolResult(
                content=[FakeTextContent("fatal: mock-host-01: deploy failed")]),
        })
        result = _run(self._registry(server).invoke(
            "ansible.get_job_stdout", {"job_id": "2"}, {}))
        self.assertEqual(result.status, "success")
        self.assertIn("deploy failed", result.data["text"])

    def test_server_reported_launch_error_is_not_a_success(self) -> None:
        server = FakeServer(responses={
            LAUNCH_SERVER_TOOL: FakeCallToolResult(
                content=[FakeTextContent("template not found")], is_error=True),
        })
        result = _run(self._registry(server).invoke(LAUNCH_TOOL, dict(_LAUNCH_PARAMS), {}))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error["code"], "MCP_TOOL_ERROR")


class ReconciliationTests(unittest.TestCase):
    """SPEC-086 R-2/R-4: a timed-out launch reconciles by job-state query, never
    re-fires. At-most-one-dispatch per approved card is the inherited durable
    claim / worker property (SPEC-038/063 — proven by the agent-platform
    run-guard and execution-invocation suites); the gateway-side contract
    proven here is that reconciliation is a READ, leaving one launch record."""

    def _server(self):
        return FakeServer(responses={
            LAUNCH_SERVER_TOOL: TimeoutError("launch timed out"),
            "controller.jobs_read": FakeCallToolResult(
                structured_content={"job_id": "2", "status": "successful"}),
        })

    def test_timed_out_launch_reconciles_by_query_with_one_launch_record(self) -> None:
        server = self._server()
        registry = ToolRegistry(allow_mutating=True)
        _connector(ANSIBLE_ADMITTED_TOOLS, server=server).register_tools(registry)
        first = _run(registry.invoke(LAUNCH_TOOL, dict(_LAUNCH_PARAMS), {}))
        self.assertEqual(first.status, "error")
        self.assertEqual(first.error["code"], "MCP_TRANSPORT_ERROR")
        # The retry path is a job-state QUERY (OQ-4), not a second launch.
        second = _run(registry.invoke("ansible.get_job", {"job_id": "2"}, {}))
        self.assertEqual(second.status, "success")
        self.assertEqual(second.data["status"], "successful")
        launches = [c for c in server.calls if c[0] == LAUNCH_SERVER_TOOL]
        self.assertEqual(len(launches), 1)
        self.assertEqual(server.calls[-1][0], "controller.jobs_read")

    def test_reconciliation_audit_shows_the_query_not_a_second_dispatch(self) -> None:
        server = self._server()
        connector = _connector(ANSIBLE_ADMITTED_TOOLS, server=server)
        response1, event1, _log1 = _invoke_captured(
            connector, LAUNCH_TOOL, dict(_LAUNCH_PARAMS), allow_mutating=True)
        self.assertEqual(json.loads(response1.body)["status"], "error")
        self.assertEqual(event1["details"]["tool_name"], LAUNCH_TOOL)
        self.assertEqual(event1["details"]["failure_class"], "target_unavailable")
        response2, event2, _log2 = _invoke_captured(
            connector, "ansible.get_job", {"job_id": "2"}, allow_mutating=True)
        self.assertEqual(response2.status_code, 200)
        self.assertEqual(event2["event_type"], "tool_invoked")
        self.assertEqual(event2["details"]["tool_name"], "ansible.get_job")
        self.assertEqual(event2["outcome"], "success")
        launches = [c for c in server.calls if c[0] == LAUNCH_SERVER_TOOL]
        self.assertEqual(len(launches), 1)


class WriteTierAuditPolicyTests(unittest.TestCase):
    """SPEC-086 R-6: the launch audit rides the existing write-tier family
    (five-field attribution + dev ``acting_service`` mode), and the inherited
    ``tools:mutate`` gate denies every role without the grant before dispatch."""

    def _pending_server(self):
        return FakeServer(responses={
            LAUNCH_SERVER_TOOL: FakeCallToolResult(
                structured_content={"job_id": 2, "status": "pending"}),
        })

    def test_launch_audit_carries_five_fields_and_acting_service_mode(self) -> None:
        response, event, _log = _invoke_captured(
            _connector(ANSIBLE_ADMITTED_TOOLS, server=self._pending_server()),
            LAUNCH_TOOL, dict(_LAUNCH_PARAMS), allow_mutating=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(event["event_type"], "tool_invoked")
        self.assertEqual(event["subject"], "user-carol")
        self.assertEqual(event["username"], "carol.ops")
        self.assertEqual(event["actor"], "agent-platform")
        self.assertNotEqual(event["subject"], event["actor"])
        self.assertEqual(event["roles"], ["operator"])
        details = event["details"]
        self.assertEqual(details["target_system"], "ansible")
        self.assertEqual(details["tool_name"], LAUNCH_TOOL)
        self.assertEqual(details["risk_level"], "write")
        self.assertEqual(event["outcome"], "success")
        # OQ-5: the dev write addresses the mock as the acting service — the
        # audit names the mode, never implying target-side per-user RBAC.
        self.assertEqual(details["target_identity_mode"], "acting_service")

    def test_non_granted_roles_are_denied_before_dispatch(self) -> None:
        for role in ("developer", "read-only-observer", "auditor"):
            with self.subTest(role=role):
                identity = IdentityContext(
                    subject="user-x", username="x.ops", roles=[role],
                    actor="agent-platform",
                )
                server = self._pending_server()
                response, event, _log = _invoke_captured(
                    _connector(ANSIBLE_ADMITTED_TOOLS, server=server),
                    LAUNCH_TOOL, dict(_LAUNCH_PARAMS), identity=identity,
                    allow_mutating=True,
                )
                self.assertEqual(response.status_code, 403)
                self.assertEqual(event["event_type"], "policy_decision")
                self.assertEqual(event["outcome"], "deny")
                self.assertEqual(server.calls, [])
                if role in ("developer", "read-only-observer"):
                    # tools:invoke passes; the write tier's tools:mutate gate
                    # is the refusal (SPEC-021 R-1 risk-tier gating).
                    self.assertEqual(event["details"]["action"], "tools:mutate")
                    self.assertEqual(event["details"]["risk_level"], "write")

    def test_no_secret_bearing_extra_vars_value_reaches_audit_or_logs(self) -> None:
        secret = "SUPERSECRET-HOST-9"
        params = dict(_LAUNCH_PARAMS)
        params["extra_vars"] = {"target_host": secret, "app_version": "1.2.3"}
        server = self._pending_server()
        response, event, log_str = _invoke_captured(
            _connector(ANSIBLE_ADMITTED_TOOLS, server=server),
            LAUNCH_TOOL, params, allow_mutating=True,
        )
        self.assertEqual(response.status_code, 200)
        # The gateway audit records no raw parameters; the secret-bearing
        # value never appears in the durable event or the structured log.
        self.assertNotIn(secret, json.dumps(event) + log_str)
        # The dispatch truly ran with the declared key forwarded.
        self.assertEqual(server.calls[-1][1]["extra_vars"]["target_host"], secret)


if __name__ == "__main__":
    unittest.main()
