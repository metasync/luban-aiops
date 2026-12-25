"""Ansible MCP binding — read discovery + write-tier runbook launch and
check-mode preview (SPEC-069 R-2/R-6; SPEC-086 R-1; SPEC-088 R-1).

This is the **configuration** the generic adapter consumes for the Ansible
target — the admitted tool allowlist, each tool's canonical name, its
gateway-owned JSON-Schema argument shape, and its tier. None of it comes from
the server: the gateway owns admission and tier, and a server-advertised hint is
never trusted.

**Server target (R-6, corrected at the supply-chain review).** The production
target is Red Hat's ``ansible/aap-mcp-server`` (Apache-2.0; streamable-HTTP at
``/mcp`` + bearer), whose read tools are generated from AAP's published
``controller.*`` OpenAPI operationIds. The ``server_name`` values below follow
that convention so the *same* binding runs against production AAP and against
the in-cluster **thin mock** (R-6) that mirrors this surface for CI. The Stage-0
pick ``SurgeX-Labs/awx-mcp-server`` was **dropped** at the R-6 review: it is
stdio-only MCP (its network mode is a non-MCP REST API), declares no license,
and pins ``mcp>=1.0.0`` against this gateway's ``mcp==2.3.0``.
``lycorp-jp/awx-mcp`` (Apache-2.0; streamable-HTTP; native ``AWX_MCP_READ_ONLY``)
is the recorded open-source AWX alternative — bound by swapping these
``server_name``/``argument_map`` values as config, never an adapter-code change.

AAP's mutating operations are admitted **one at a time on a named need**
(SPEC-086 OQ-1): ``controller.job_templates_launch_create`` is the single
promoted write-tier launch (below); ``controller.workflow_job_templates_launch_create``
and ``controller.projects_update`` stay **never admitted at any tier** — they
are absent from :data:`ANSIBLE_ADMITTED_TOOLS`, so the allowlist denies them
(R-2/R-3). The ``--check`` dry-run preview deferred by SPEC-086 OQ-6 ships as
SPEC-088's second typed tool on the **same** server operation, with
``check_mode`` pinned to ``true`` gateway-side — plan facts only, still write
tier (SPEC-069 OQ-3: a preview is never a read-tier guarantee). Several server
*read* tools are deliberately not admitted — no use case yet; admit later only
on a named need.

One honest gap: no host ``gather_facts``/facts tool is admitted, so live fact
gathering is deferred (the native ``ansible-inventory`` fallback or a later
server tool) rather than faked (OQ-5 "defer, don't fake").

The exact AAP operationIds and argument *names* are confirmed against the real
server's ``inputSchema`` at the documented operator validation step (real AAP is
licensed, so CI makes no live external call — OQ-5); where a canonical parameter
must be renamed, ``argument_map`` carries it as config — never an adapter-code
change.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING

from tool_gateway.ingestion.mcp_adapter import (
    AdmittedTool,
    McpIngestionConnector,
    McpTransport,
)

if TYPE_CHECKING:
    from tool_gateway.core.config import GatewaySettings

CATEGORY = "ansible"
SOURCE_SYSTEM = "ansible"

# Server tools that MUTATE and stay never admitted at any tier (absent from
# the allowlist below). Tests assert no canonical tool maps to one of these.
# SPEC-086 R-1: ``controller.job_templates_launch_create`` was promoted out of
# this set — the single named-need write-tier launch (OQ-1).
DENIED_SERVER_TOOLS = frozenset({
    "controller.workflow_job_templates_launch_create",
    "controller.projects_update",
})
# Server read tools deliberately not admitted (no use case yet).
NOT_ADMITTED_SERVER_TOOLS = frozenset({
    "controller.job_templates_read",
    "controller.jobs_list",
    "controller.job_events_list",
    "controller.projects_list",
})

_NAME_FILTER_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "name_filter": {
            "type": "string",
            "description": "Optional substring to filter results by name.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 500,
            "description": "Maximum number of results to return (1-500).",
        },
    },
}

# SPEC-086 R-1/OQ-3: the launch schema is gateway-owned and fixed at config
# time — declared keys only, with a bounded ``extra_vars`` key set the A-1
# adapter projection enforces (an invented key at either level never reaches
# the server). SPEC-088 R-4 pins this shape byte-identical.
_LAUNCH_PARAMETERS_SCHEMA: dict = {
    "type": "object",
    "required": ["job_template_id", "inventory"],
    "properties": {
        "job_template_id": {
            "type": "string",
            "description": "Job template (runbook) ID to launch.",
        },
        "inventory": {
            "type": "string",
            "description": "Inventory name or ID the runbook targets.",
        },
        "extra_vars": {
            "type": "object",
            "description": (
                "Bounded runbook variables. Only the declared keys "
                "are forwarded; any other key is dropped."
            ),
            "properties": {
                "target_host": {
                    "type": "string",
                    "description": "Managed host the runbook targets.",
                },
                "app_version": {
                    "type": "string",
                    "description": "Application version to deploy.",
                },
            },
        },
    },
}

# SPEC-088 R-1: the check-preview schema is the launch's declared keys PLUS a
# required ``check_mode`` pinned to ``true`` (the generic ``const`` validation
# discipline). Any other value — ``false``, ``"true"``, or omission — fails
# closed gateway-side with INVALID_PARAMETERS before the server is contacted,
# so the model can never turn a preview into a real launch through this tool.
_CHECK_PARAMETERS_SCHEMA: dict = copy.deepcopy(_LAUNCH_PARAMETERS_SCHEMA)
_CHECK_PARAMETERS_SCHEMA["required"] = [
    *_LAUNCH_PARAMETERS_SCHEMA["required"], "check_mode",
]
_CHECK_PARAMETERS_SCHEMA["properties"]["check_mode"] = {
    "type": "boolean",
    "const": True,
    "description": (
        "Pinned to true: this tool only ever launches a check-mode preview."
    ),
}

# The admitted discovery set (Stage-0 item 2), one typed tool per named
# capability. The six read entries are ``risk_level="read"``; the SPEC-086
# launch and SPEC-088 check preview below are ``risk_level="write"`` — the
# gateway owns the tier; a server-advertised hint can never change it.
ANSIBLE_ADMITTED_TOOLS: tuple[AdmittedTool, ...] = (
    AdmittedTool(
        server_name="controller.inventories_list",
        name="ansible.list_inventories",
        description="List Ansible inventories with optional name filtering.",
        risk_level="read",
        category=CATEGORY,
        parameters_schema=_NAME_FILTER_SCHEMA,
    ),
    AdmittedTool(
        server_name="controller.inventories_read",
        name="ansible.get_inventory",
        description="Get one inventory's details, including its hosts and groups.",
        risk_level="read",
        category=CATEGORY,
        parameters_schema={
            "type": "object",
            "required": ["inventory"],
            "properties": {
                "inventory": {
                    "type": "string",
                    "description": "Inventory name or ID.",
                },
            },
        },
    ),
    AdmittedTool(
        server_name="controller.job_templates_list",
        name="ansible.list_job_templates",
        description="List Ansible job templates with optional name filtering.",
        risk_level="read",
        category=CATEGORY,
        parameters_schema=_NAME_FILTER_SCHEMA,
    ),
    AdmittedTool(
        server_name="controller.jobs_read",
        name="ansible.get_job",
        description="Get one job's details and current status by ID.",
        risk_level="read",
        category=CATEGORY,
        parameters_schema={
            "type": "object",
            "required": ["job_id"],
            "properties": {
                "job_id": {
                    "type": "string",
                    "description": "Job ID.",
                },
            },
        },
    ),
    AdmittedTool(
        server_name="controller.jobs_stdout_retrieve",
        name="ansible.get_job_stdout",
        description="Retrieve a job's stdout/log output, optionally tail-bounded.",
        risk_level="read",
        category=CATEGORY,
        parameters_schema={
            "type": "object",
            "required": ["job_id"],
            "properties": {
                "job_id": {
                    "type": "string",
                    "description": "Job ID.",
                },
                "tail": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5000,
                    "description": "Return only the last N lines (1-5000).",
                },
            },
        },
    ),
    AdmittedTool(
        server_name="controller.ping_list",
        name="ansible.get_environment_health",
        description=(
            "Report the Ansible control-plane's health/readiness. A pure read "
            "of platform state; it launches nothing."
        ),
        risk_level="read",
        category=CATEGORY,
        parameters_schema={"type": "object", "properties": {}},
    ),
    # SPEC-086 R-1: the promoted write-tier runbook launch (OQ-1); SPEC-088
    # adds the check preview below on the same server operation.
    # MACHINERY PROOF ONLY — never a production posture: the dev write runs
    # against the ansible-dev mock under ``acting_service`` behind the
    # ``mutating-dev`` gate; the production user-delegated write path stays
    # gated on SPEC-070/DI-070 (OQ-5). The registry refuses this entry unless
    # ``allow_mutating`` is set, so the read-tier posture renders it absent.
    # The schema is gateway-owned and fixed at config time (OQ-3): declared
    # keys only, with a bounded ``extra_vars`` key set the A-1 adapter
    # projection enforces — an invented key at either level never reaches the
    # server. The description carries the launch→outcome contract (OQ-2/OQ-6):
    # the result is the launch fact, never a verified runbook success.
    AdmittedTool(
        server_name="controller.job_templates_launch_create",
        name="ansible.launch_job_template",
        description=(
            "Launches a runbook job template. Returns a job id and initial "
            "status (pending) — not a verified success. Poll ansible.get_job "
            "to confirm the terminal outcome."
        ),
        risk_level="write",
        category=CATEGORY,
        parameters_schema=_LAUNCH_PARAMETERS_SCHEMA,
    ),
    # SPEC-088 R-1/R-2: the check-mode preview — the SPEC-086 OQ-6 named
    # follow-up. MACHINERY PROOF ONLY — never a production posture: same
    # ansible-dev mock under ``acting_service`` behind the ``mutating-dev``
    # gate as the launch; the production user-delegated path (check included)
    # stays gated on SPEC-070/DI-070. Write tier, NOT read (SPEC-069 OQ-3):
    # check mode still connects to managed hosts and non-checkable modules
    # can act, so the distinct-approver gate is unchanged. Bound to the SAME
    # server operation as the launch; the pinned ``check_mode`` const is
    # enforced gateway-side fail-closed. The description carries the
    # plan-facts-only contract: would_change is never "applied", and a
    # not-checkable module is reported, never silently "no change".
    AdmittedTool(
        server_name="controller.job_templates_launch_create",
        name="ansible.check_job_template",
        description=(
            "Launches a runbook job template in CHECK MODE (dry-run preview): "
            "applies nothing. Returns a job id and initial status (pending) — "
            "plan facts only, not a verified success. Poll ansible.get_job "
            "for the terminal plan facts: per-task verdicts "
            "would_change/ok/skipped/not_checkable plus summary counts. "
            "would_change means 'would change', never 'applied'; a "
            "not_checkable module is reported explicitly, never silently "
            "no change. Running the runbook for real is a fresh "
            "ansible.launch_job_template call with its own approval."
        ),
        risk_level="write",
        category=CATEGORY,
        parameters_schema=_CHECK_PARAMETERS_SCHEMA,
    ),
)


def build_ansible_mcp_connector(
    settings: "GatewaySettings",
    *,
    delegated_client: object | None = None,
) -> McpIngestionConnector:
    """Construct the generic adapter bound to the Ansible config above.

    The endpoint, transport, timeout, and optional credential set are operator
    configuration (never model-selected); the admitted-tool allowlist and tiers
    are the gateway-owned config above. This is the same adapter class a future
    ServiceNow binding (SPEC-067) or an AAP read-only-mode config reuses.

    ``delegated_client`` is the SPEC-070 send-path user-delegated acquisition
    client (``None`` when delegated mode is off, so a delegated credential set
    then fails closed). It is threaded into the adapter's authentication seam;
    the machine-grant token client the adapter builds internally is unchanged.
    """
    transport = McpTransport(
        kind=settings.ansible_mcp_transport,
        url=settings.ansible_mcp_url,
        command=settings.ansible_mcp_command,
        args=tuple(settings.ansible_mcp_args),
        timeout_ms=settings.ansible_mcp_timeout_ms,
    )
    # ``target_identity_mode`` stays at its default (``acting_service``): the
    # self-hosted dev server is addressed with the acting service's own credential
    # or a loopback session, never the requesting user's delegated identity. The
    # production ``user_delegated`` mode is SPEC-070's seam and is deliberately not
    # wired here (R-4); the audit record still names the mode so it never implies
    # target-side per-user RBAC the dev topology does not provide.
    return McpIngestionConnector(
        transport=transport,
        admitted=ANSIBLE_ADMITTED_TOOLS,
        source_system=SOURCE_SYSTEM,
        credential_set=settings.ansible_mcp_credential_set,
        credential_sets_path=settings.ansible_mcp_credential_sets_path,
        delegated_client=delegated_client,
    )
