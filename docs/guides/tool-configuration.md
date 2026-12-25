# Tool and Connector Guide

An inventory of available tools and a per-connector activation checklist for operators
configuring the platform's tool execution framework.

## Tool Inventory

Tools are registered with a risk tier (`read`, `write`, or `admin`). Read tools are invoked
under the `tools:invoke` action; mutating tools (`write`/`admin`) additionally require the
deny-by-default `tools:mutate` action and always execute behind a human confirmation
(SPEC-021). The agent discovers available tools via `tools:list` and invokes them via
`tools:invoke`. All actions are governed by the policy bundle; the full approval model is
covered in the [Approval and HITL Governance Guide](approval-and-hitl.md).

### Kubernetes Connector Tools

| Tool | Description | Parameters | Risk |
|---|---|---|---|
| `k8s.list_pods` | List pods in a namespace with optional label filtering | `namespace` (optional), `label_selector` (optional) | read |
| `k8s.get_pod` | Get detailed status of a specific pod | `name` (required), `namespace` (optional) | read |
| `k8s.get_events` | List Kubernetes events in a namespace | `namespace` (optional), `field_selector` (optional) | read |
| `k8s.get_pod_logs` | Retrieve recent logs from a pod container | `name` (required), `namespace` (optional), `container` (optional), `tail_lines` (default 100, max 1000) | read |
| `k8s.delete_pod` | Delete a single named pod — the platform's bounded "restart" primitive; the owning controller recreates the pod. One named object per invocation, no selector/wildcard variants. Requires `GATEWAY_MUTATING_TOOLS_ENABLED=true` plus opt-in pod-delete RBAC; every execution parks for human confirmation (SPEC-021) | `name` (required), `namespace` (optional) | write |

### Elastic Connector Tools

| Tool | Description | Parameters | Risk |
|---|---|---|---|
| `elastic.search_logs` | Search logs using KQL or simple text | `query` (required), `index` (default `*`), `time_range_minutes` (default 15, max 1440), `max_results` (default 50, max 200) | read |
| `elastic.get_service_health` | Get aggregated health metrics for a service | `service_name` (required), `time_range_minutes` (default 15, max 1440) | read |
| `elastic.get_active_alerts` | List active alerts, optionally filtered by severity | `severity` (optional: `critical`, `warning`, `info`), `max_results` (default 50, max 200) | read |

### Skills Connector Tools

| Tool | Description | Parameters | Risk |
|---|---|---|---|
| `skills.search` | Search team-owned skills across all federated sources, ranked deterministically; query words match OR-wise, so partial matches still rank | `query` (required), `source` (optional), `tag` (optional), `limit` (default 5, max 20) | read |
| `skills.get` | Fetch one full skill record by namespaced id | `skill_id` (required, `<source_id>/<slug>`) | read |
| `skills.list` | List registered skills (summaries, no bodies) to discover what guidance exists | `source` (optional), `tag` (optional), `limit` (default/max 20), `offset` (default 0) | read |

### Incidents Connector Tools

| Tool | Description | Parameters | Risk |
|---|---|---|---|
| `incidents.list` | List tracked incidents (summary fields, newest first) with optional status/severity/source filters | `status` (optional: `new`, `triaging`, `triaged`, `triage_failed`, `resolved`), `severity` (optional: `critical`, `warning`, `info`), `source` (optional: `alertmanager`, `manual`), `limit` (default 20), `offset` (default 0) | read |
| `incidents.get` | Fetch one full incident record including the latest triage report and connector dispatch outcomes | `incident_id` (required, `inc-...`) | read |

### Browser Connector Tools (SPEC-049)

Bounded web-application checks through a headless browser. The tools
run in the per-chat-session browser context whose page state they
share — the pool is keyed by the chat session id (forwarded as a
trusted correlation handle with an identity-subject fallback), so a
flow the owner binds on the read path survives the approver's HITL
resume on the write path. Navigation is deny-by-default: only origins
in `GATEWAY_BROWSER_ALLOW_ORIGINS` are visited (redirect landings are
re-checked too).

| Tool | Description | Parameters | Risk |
|---|---|---|---|
| `web.navigate` | Open a URL in the session's browser and wait for load; optionally bind a skill's declared flow (`web_target`/`risk_class`) | `url` (required), `skill_id` (optional) | read |
| `web.snapshot` | Enumerate the page's interactive elements with addressable refs (`[n] <tag> ...`); values are masked for password fields and filled credentials | none | read |
| `web.screenshot` | Capture a bounded JPEG screenshot (base64), with `title`/`url` beside it | none | read |
| `web.fill_credential` | Fill a ref's field from a platform-managed credential set; never echoes the value, never runs without a bound flow | `ref` (required), `credential_set` (required), `field` (required: `username`/`password`) | read |
| `web.extract` | Extract structured data from DOM elements matching a CSS selector; a `<table>` yields headers and rows, other elements yield a list of text items | `selector` (required), `max_rows` (optional, default 100, cap 500) | read |
| `web.wait_for` | Wait for an element matching a CSS selector to reach a state — useful for pages that load data asynchronously | `selector` (required), `state` (optional: `attached`/`detached`/`visible`/`hidden`, default `visible`), `timeout_ms` (optional, default 5000, cap 30000) | read |
| `web.hover` | Hover over an element identified by a snapshot ref to reveal tooltips, dropdown menus, or popover actions | `ref` (required) | read |
| `web.scroll` | Scroll the page by the given pixel offsets | `delta_x` (optional, default 0), `delta_y` (optional, default 300) | read |
| `web.switch_frame` | Switch the browser context into an iframe; later operations target the frame's document, and a `web.navigate` resets to the main frame | `selector` (required) | read |
| `web.click` | Click a snapshot ref inside a bound `write`-class flow; one HITL gate per flow, step budget enforced | `ref` (required) | write |
| `web.type` | Type text into a snapshot ref inside a bound `write`-class flow | `ref` (required), `text` (required) | write |
| `web.select` | Select an option from a `<select>` element by ref; write tier because the model-chosen value is the payload of the change | `ref` (required), `value` (required) | write |
| `web.press_key` | Press a keyboard key (e.g. `Enter`, `Escape`, `Tab`); an optional ref is focused first, otherwise the key goes to the active page/frame | `key` (required), `ref` (optional) | write |
| `web.upload_file` | Upload a file to an `<input type=file>` element by ref; the filename resolves against the configured upload directory (path traversal denied) | `ref` (required), `filename` (required) | write |
| `web.evaluate` | Execute JavaScript in the page context; write tier because arbitrary JS can mutate the DOM and read back masked secrets, so it inherits the HITL gate | `expression` (required) | write |

> **Browser checks are layered with the HITL model (SPEC-049/SPEC-050).** The
> nine read-class tools (`web.navigate`, `web.snapshot`, `web.screenshot`,
> `web.fill_credential`, `web.extract`, `web.wait_for`, `web.hover`,
> `web.scroll`, `web.switch_frame`) are auto-allowed. The six write-class tools
> (`web.click`, `web.type`, `web.select`, `web.press_key`, `web.upload_file`,
> `web.evaluate`) always park for confirmation. A write call runs either under a
> bound, approved `write`-class flow — where the deviation guard refuses it if
> the live origin drifts off the flow's target, the flow is denied or read-only,
> or its `GATEWAY_BROWSER_FLOW_MAX_STEPS` budget is spent — or ad-hoc with no
> flow bound, where it parks its own per-action card and the live origin is
> still re-checked against the allowlist (SPEC-054 R-2). It never runs silently.

> **Mutating tools are triple-gated (SPEC-021).** A `write`/`admin` tool registers only when
> `GATEWAY_MUTATING_TOOLS_ENABLED=true`, invokes only for roles granted the deny-by-default
> `tools:mutate` policy action, and never executes without an operator confirmation through
> the HITL bridge. See the [Approval and HITL Governance Guide](approval-and-hitl.md) for
> the full model and the activation checklist below for `k8s.delete_pod`.

### HTTP Connector Tools (SPEC-058)

Bounded HTTP service checks against a server-side origin allowlist. Unlike
the config-base-URL connectors below (the `cmdb.lookup` shape documented in
[Adding a Tool](adding-a-tool.md)), the **model supplies the full URL**, so
these tools inherit `web.navigate`'s discipline rather than `cmdb.lookup`'s:
deny-by-default origins, GET redirects that halt the moment they leave the
allowlist (at most three hops), and refusal of any loopback / link-local /
multicast literal even if it is listed. POST redirects are never followed:
the approved mutation is confined to the URL shown on the card. Both report
through the standard `ToolResult` envelope, and
there is deliberately **no `headers` parameter** — a credential resolves by
reference from a named set, never as a model-supplied literal.

| Tool | Description | Parameters | Risk |
|---|---|---|---|
| `http.get` | Fetch a URL and report its status, projected headers and body — the read-only "is this service healthy / what does its API say" check. The origin must be allowlisted; an upstream 4xx/5xx is reported as the status, not as a tool failure | `url` (required), `timeout_ms` (default 10000, max 30000), `max_bytes` (default/cap `GATEWAY_HTTP_MAX_RESPONSE_BYTES`), `credential_set` (optional) | read |
| `http.post` | POST a small JSON body to an allowlisted origin — a non-browser HTTP mutating primitive; parks exactly one `action` confirmation card. One URL per call; the body is bounded to depth 2, 32 keys and `GATEWAY_HTTP_MAX_REQUEST_BYTES`. A non-2xx response reports `mutation_confirmed: false`. Requires `GATEWAY_MUTATING_TOOLS_ENABLED=true` | `url` (required), `body` (optional JSON object), `timeout_ms` (default 10000, max 30000), `credential_set` (optional) | write |

> **The allowlist is the bound (SPEC-058 R-2).** `http.get`/`http.post` are
> gated on `GATEWAY_HTTP_ENABLED`; even when enabled, a request is refused
> unless its origin is in `GATEWAY_HTTP_ALLOW_ORIGINS`, and a redirect that
> leaves the allowlist halts with `HTTP_REDIRECT_NOT_ALLOWED`. `http.post` is
> write-tier, so it registers only when `GATEWAY_MUTATING_TOOLS_ENABLED=true`
> and rides the same triple gate as `k8s.delete_pod`.

A projected `location` header is query-masked just like `url`. A POST redirect
refusal stops further requests but cannot undo the initial POST: inspect the
target state before retrying, since the first request may already have mutated it.

### Secrets Connector Tools (SPEC-062)

| Tool | Parameters | Risk / permission |
|---|---|---|
| `secrets.generate_password` | `policy` (default `default`), optional `length`, `exclude_ambiguous`, `handoff` (`portal_copy` default or `none`) | read; `tools:invoke`; no approval |
| `secrets.deliver` | `channel="email"`, `password`, `recipient` | write; `tools:invoke` + `tools:mutate` + `secrets:deliver`; action approval |

Generation reads [the password-policy contract](../../shared/shared-contracts/policies/password-policy.yaml)
and uses a CSPRNG. `generated_password` is raw only in working context; evidence,
prose, snapshots and approval projections mask it. Portal-copy is folded into
generation and is **not** a `secrets.deliver` channel. The metadata-only delivery
frame produces an explicit one-time **Copy password** control. Replay never
redeems automatically. Expired/spent values are not recoverable from history.

Activation checklist:

- Enable `GATEWAY_SECRETS_ENABLED`; ensure the configured policy is readable.
- Verify delegation and `tools:invoke`; portal copy needs HTTPS or localhost and
  browser clipboard permission. No SMTP or mutating switch is needed.
- For email, enable mutating tools, HITL and the signed execution worker; review
  `tools:mutate` and `secrets:deliver` policy grants, then `make sync-policy`.
- Configure STARTTLS SMTP host/sender and optional authentication using the
  dedicated Secret. Keep the agent/gateway recipient allowlists in sync.
  Outside-list approvals require an explicit checkbox acknowledgment; strict
  mode refuses them. Tier-2 self-approval remains blocked.
- Use one replica for memory; for scale-out select Redis and verify no startup
  fallback. See [configuration and Redis constraints](configuration-reference.md#secure-password-generation-and-delivery-spec-062).

Errors: `INVALID_PARAMETERS` covers invalid/unsatisfiable policy or inputs;
`EMAIL_NOT_CONFIGURED` means no TLS-enabled SMTP sender is available;
`EMAIL_RECIPIENT_NOT_ALLOWED` is a strict-list refusal; `UPSTREAM_ERROR` is a
buffer/transport failure. Nothing is sent on the configuration/list refusals.
A timeout after SMTP acceptance can leave delivery uncertain; do not retry blindly.

Extension seam: `DeliveryChannel.send(value, recipient, context)` returns a
metadata-only `DeliveryOutcome`. Register a new external sender with
`SecretsConnector.register_channel`; generation and the buffer stay unchanged.
The dispatcher emits `secret_delivered` after successful external delivery;
`PortalCopyChannel` defers that event until actual redemption. New senders must
never log values and must preserve write-tier authorization.

### Ansible MCP Connector Tools (SPEC-069/086/088)

Read-tier access to an Ansible automation control plane (Red Hat AAP or a
self-hosted AWX) through the gateway's **server-agnostic MCP-ingestion
connector**, plus **two write-tier runbook tools** — the launch (SPEC-086)
and the check-mode dry-run preview (SPEC-088). The gateway is a
thin MCP *client*: it admits a fixed, gateway-owned allowlist of the remote
server's `controller.*` operations and exposes each as a typed `ansible.*` tool.
Six read operations are admitted, plus `ansible.launch_job_template` and
`ansible.check_job_template` at
`risk_level=write` — registered **only** when `GATEWAY_MUTATING_TOOLS_ENABLED=true`
and riding the full write-tier machinery (HITL park/resume, `tools:mutate`
deny-by-default, signed execution, durable claim). Workflow launch and project
update stay denied at any tier; the `--check` dry-run deferred by SPEC-069
OQ-2/OQ-3 and SPEC-086 OQ-6 shipped in SPEC-088 as the const-pinned
`ansible.check_job_template`, which returns **plan facts only** — per-task
`would_change`/`ok`/`skipped`/`not_checkable` verdicts plus counts through
the existing launch-and-return + read-poll contract; `would_change` never
means applied, and a not-checkable module is reported explicitly, never
silently "no change". Admission, canonical names,
argument schemas, and risk tiers are gateway config
(`ingestion/ansible_binding.py`); a server-advertised hint is never trusted and
can never raise a tier or auto-approve.

| Tool | Description | Parameters | Risk |
|---|---|---|---|
| `ansible.list_inventories` | List Ansible inventories | `name_filter` (optional), `limit` (1-500) | read |
| `ansible.get_inventory` | One inventory's hosts and groups | `inventory` (required) | read |
| `ansible.list_job_templates` | List job templates | `name_filter` (optional), `limit` (1-500) | read |
| `ansible.get_job` | One job's details and status | `job_id` (required) | read |
| `ansible.get_job_stdout` | A job's stdout, optionally tail-bounded | `job_id` (required), `tail` (1-5000) | read |
| `ansible.get_environment_health` | Control-plane health/readiness (launches nothing) | — | read |
| `ansible.launch_job_template` | Launch a runbook; returns a job id + initial status (**pending**, never a verified success) — poll `ansible.get_job` to confirm the terminal outcome | `job_template_id` (required), `inventory` (required), `extra_vars` (optional object; only the declared keys `target_host`/`app_version` are forwarded, any other key is dropped) | write |
| `ansible.check_job_template` | Launch a runbook in **CHECK MODE** (dry-run preview; applies nothing); returns a job id + initial status (**pending**) — poll `ansible.get_job` for the terminal **plan facts**: per-task `would_change`/`ok`/`skipped`/`not_checkable` verdicts + counts + a `check_mode: true` marker; a real run is a fresh launch with its own approval | the launch's declared keys plus `check_mode` (required, gateway-pinned `const true` — `false`, `"true"`, or missing fails closed `INVALID_PARAMETERS` before any server contact) | write |

> **Deny-by-default; the write tier is opt-in.** The connector registers only
> under `GATEWAY_ANSIBLE_MCP_ENABLED=true`; absent it every `ansible.*` call fails
> closed with `TOOL_NOT_FOUND`. Both write tools register only when
> `GATEWAY_MUTATING_TOOLS_ENABLED=true` additionally holds (the `mutating-dev`
> profile in dev-k8s); in the read posture they are absent from discovery and
> invoke. The other mutating AAP operations
> (`controller.workflow_job_templates_launch_create`,
> `controller.projects_update`) are absent from the allowlist, so they are never
> exposed no matter how the server describes them. The dev write tools are
> **machinery proofs only** against the in-cluster mock under `acting_service` —
> never a production posture; the production user-delegated write path is gated
> on SPEC-070/DI-070. One honest gap: no host
> `gather_facts` tool is admitted, so live fact-gathering is deferred rather than
> faked (OQ-5). An OQ-1 fallback — a single read-only
> `ansible.list_inventory_hosts` shell-out (`ansible-inventory --list`, no
> `--check`) — registers under `GATEWAY_ANSIBLE_NATIVE_ENABLED` only when no MCP
> server is wired; it proves inventory topology, not the MCP substrate.

The connector deep-dive, activation checklist, and the operator's real-AAP
read-only validation runbook are below
([Ansible MCP Connector](#ansible-mcp-connector-spec-069086088)).

### ServiceNow Connector Tools (SPEC-067)

Read-tier access to a ServiceNow ITSM instance through a gateway-owned
**REST/Table-API connector** (`ingestion/servicenow_native.py`). Stage-0
verification (2026-10-19) found the operator PDI exposes no ServiceNow MCP
server, so — per SPEC-067 OQ-3 — this is a hand-rolled REST binding mirroring
`ansible_native.py`, **not** an MCP-adapter binding; the kernel still never
becomes an MCP client. The gateway admits a fixed allowlist of six read
operations and exposes each as a typed `servicenow.*` tool. **Only reads are
admitted** — no table write, update, or attachment fetch is exposed at any tier.
Admission, canonical names, fixed tables, field projections, argument schemas,
and the read tier are gateway config (`ingestion/servicenow_binding.py`); nothing
a ServiceNow instance returns can widen them.

| Tool | Description | Parameters | Risk |
|---|---|---|---|
| `servicenow.incident.list` | List incidents (newest first), triage fields only | `limit` (1-100, default 20) | read |
| `servicenow.incident.get` | One incident by sys_id, triage fields only | `sys_id` (required, 32-hex) | read |
| `servicenow.change_request.list` | List change requests, change-review fields only | `limit` (1-100, default 20) | read |
| `servicenow.change_request.get` | One change request by sys_id | `sys_id` (required, 32-hex) | read |
| `servicenow.user.get` | One user by sys_id, identity/contact fields only | `sys_id` (required, 32-hex) | read |
| `servicenow.cmdb_ci.get` | One CMDB configuration item by sys_id | `sys_id` (required, 32-hex) | read |

> **Read-tier only, deny-by-default.** The connector registers only under
> `GATEWAY_SERVICENOW_ENABLED=true`; absent it every `servicenow.*` call fails
> closed with `TOOL_NOT_FOUND`. Deny-by-default lives at the connector admission
> allowlist `SERVICENOW_ADMITTED_TOOLS` (the action-based policy bundle names zero
> individual tools), so a write verb or a deferred capability — `problem` and
> `attachment` (a binary/exfiltration surface) — is never registered and returns
> `TOOL_NOT_FOUND` no matter what the instance holds. **Field projection is a
> safety allowlist:** each tool names the exact columns it may return and the
> connector projects every record down to that set post-response, so the
> `sys_user` read never returns `password`/`user_password` or any other credential
> column.

The connector deep-dive, activation checklist, and the operator's real-PDI
read-only validation runbook are below
([ServiceNow Connector](#servicenow-connector-spec-067)). Wiring a **real**
ServiceNow tenant end to end — tenant-side provisioning, credential custody,
live validation, restore, and day-2 operations — is the
[ServiceNow Live Integration Guide](servicenow-integration.md).

### Mutating Tool Activation Checklist (`k8s.delete_pod`)

- [ ] **`GATEWAY_MUTATING_TOOLS_ENABLED=true`** — the base commits `false`
      (while false, mutating tools are absent from discovery and invoke);
      dev-k8s opts in through the `runtime-profiles/mutating-dev` profile,
      which merges the flag into the runtime ConfigMap (SPEC-022 R-3)
- [ ] **`GATEWAY_K8S_ENABLED=true`** — the Kubernetes connector must be active
- [ ] **Pod-delete RBAC** — the Role/RoleBinding rides the `mutating-dev`
      profile (`tool-gateway-pod-delete.yaml`); it is never part of the
      default read-only ClusterRole
- [ ] **HITL confirmation enabled** — `AGENT_HITL_CONFIRM_TIMEOUT > 0` on agent-platform;
      while bridging is disabled, agent-platform excludes mutating tools from the toolkit
      entirely
- [ ] **`tools:mutate` grants reviewed** — the default bundle grants the action to
      `platform-admin` and `operator` only; confirm the live matrix
      (`GET /api/v1/policy/matrix`) matches your intent
- [ ] **`chat:confirm` grants reviewed** — the confirmer needs `chat:confirm` (granted to
      `platform-admin`, `approver`, `operator`, `developer` by default)

### Browser Tool Activation Checklist (`web.*`, SPEC-049)

- [ ] **`GATEWAY_BROWSER_ENABLED=true`** — the base commits `false`
      (while false, `web.*` tools are absent from discovery and invoke);
      dev-k8s opts in through the `runtime-profiles/browser-dev` profile,
      which merges the flag into the runtime ConfigMap and adds the
      `chromium-headless-shell` sidecar
- [ ] **`GATEWAY_BROWSER_ALLOW_ORIGINS=<origins>`** — comma-separated;
      deny-by-default: an empty list refuses all navigation
- [ ] **CDP endpoint reachable** — `GATEWAY_BROWSER_CDP_ENDPOINT`
      (default `ws://localhost:9222`); the dev sidecar runs in the
      tool-gateway pod, so the default works in the `browser-dev`
      posture
- [ ] **Credential sets (optional)** — `GATEWAY_BROWSER_CREDENTIAL_SETS`
      points at a secret-mounted JSON file; dev provides
      `sync-browser-credentials.sh`; without it `web.fill_credential`
      fails closed at call time. It resolves `basic` sets only (a browser
      form fill has no bearer/OAuth2 form) and fails closed on any other
      scheme — see the Credential-Set File section below
- [ ] **HITL confirmation enabled for write-class flows** —
      `AGENT_HITL_CONFIRM_TIMEOUT > 0` on agent-platform; `web.click` and
      `web.type` are write-tier, so a `write`-class flow parks exactly one
      confirmation card before its first interaction, on top of the
      write-tier admission (`GATEWAY_MUTATING_TOOLS_ENABLED`) and the
      `tools:mutate` policy grant
- [ ] **Skills with `web_target`/`risk_class`** — flows bind to a
      skill's declared target; see the Skills Guide's frontmatter
      section

### HTTP Tool Activation Checklist (`http.*`, SPEC-058)

- [ ] **`GATEWAY_HTTP_ENABLED=true`** — the base commits `false`
      (while false, `http.*` tools are absent from discovery and invoke
      returns `TOOL_NOT_FOUND`); dev-k8s opts in through the
      `runtime-profiles/browser-dev` profile, which merges the flag and the
      `acme-admin` dev origin (SPEC-059 R-5)
- [ ] **`GATEWAY_HTTP_ALLOW_ORIGINS=<origins>`** — comma-separated;
      deny-by-default: an empty list refuses every URL with
      `HTTP_ORIGIN_NOT_ALLOWED`. The base names no origin (SPEC-050 R-11)
- [ ] **`GATEWAY_MUTATING_TOOLS_ENABLED=true` for `http.post`** — `http.post`
      is write-tier, so it registers only under the mutating flag with the
      `tools:mutate` policy grant reviewed; `http.get` (read-tier) needs no
      bundle change
- [ ] **HITL confirmation enabled for `http.post`** —
      `AGENT_HITL_CONFIRM_TIMEOUT > 0` on agent-platform; while bridging is
      disabled, agent-platform excludes write-tier tools from the toolkit
      entirely, so `http.post` never reaches the model
- [ ] **Credential sets (optional)** — `GATEWAY_HTTP_CREDENTIAL_SETS` points at
      a secret-mounted JSON file and **defaults to the browser path**
      (`GATEWAY_BROWSER_CREDENTIAL_SETS`) when unset, so one mounted secret
      serves both surfaces; without it a `credential_set` reference fails
      closed at call time with `CREDENTIAL_SET_NOT_FOUND`. `http.*` resolves
      all three schemes (`basic`, `bearer`, `oauth2_client_credentials`) — see
      the Credential-Set File section below

> **Dev target.** The repository ships one: [`samples/acme-admin`](../../samples/acme-admin/),
> a FastAPI console deployed out-of-band with `make deploy-sample-app` (the
> platform base overlay names no sample origin, per SPEC-050 R-11). It is on
> both allowlists in the `browser-dev` profile, so `http.get`, `http.post` and
> `web.*` all reach the same store — which is what lets
> [`samples/acme-admin/lock-unlock-user`](../../samples/acme-admin/lock-unlock-user/)
> change something over HTTP and
> [`samples/acme-admin/user-status`](../../samples/acme-admin/user-status/)
> read it back off a rendered page. `make deploy-sample-app` asserts the
> allowlists, the credential set and `GATEWAY_HTTP_ENABLED` in the live config
> before it exits 0, so a failed run names the checkbox you missed.

**HTTP connector error codes.** Both tools report a structured code in the
`ToolResult`: `INVALID_PARAMETERS` (missing/bad `url`, URL userinfo, malformed
body, or body depth/key overflow), `HTTP_SCHEME_NOT_ALLOWED` (non-http/https),
`HTTP_ORIGIN_NOT_ALLOWED` (origin not allowlisted, or a
loopback/link-local/multicast literal — a `denied` result),
`HTTP_REDIRECT_NOT_ALLOWED` (a GET hop left the allowlist, exceeded the
three-hop limit, or a POST returned a redirect), `HTTP_URL_SECRET_NOT_ALLOWED`
(a POST URL carried a secret-bearing query parameter), `HTTP_BODY_TOO_LARGE`
(serialized body over the byte limit),
`HTTP_TIMEOUT`, `TOOL_EXECUTION_ERROR` (connection failure), `UPSTREAM_ERROR`,
`CREDENTIAL_SET_NOT_FOUND`, and `CREDENTIAL_ACQUISITION_FAILED` (a
`credential_set`'s scheme could not be resolved into outbound auth — a missing
field, or an OAuth2 token the gateway could not acquire; the target is never
called unauthenticated). An upstream 4xx/5xx is **not** an error: it is
reported as `status: "success"` with the real code in `data.status` (and
`data.mutation_confirmed: false` for a non-2xx POST), so a skill can assert on
the fact rather than having the gateway swallow it.

## Credential-Set File (SPEC-049 R-5, SPEC-068)

`web.fill_credential` (browser) and `http.get`/`http.post` (HTTP) resolve a
`credential_set` **by name** from one secret-mounted JSON file — never an inline
env value, never committed. `GATEWAY_HTTP_CREDENTIAL_SETS` points at it and
**defaults to** `GATEWAY_BROWSER_CREDENTIAL_SETS`, so a single mounted secret
serves both surfaces. In dev, `sync-browser-credentials.sh` writes it into the
`tool-gateway-browser-credentials` secret (key `credential-sets.json`); an
operator supplies their own sets with `BROWSER_CREDENTIAL_SETS_FILE=<path>`.

Each entry carries an optional `scheme` (default `basic`, byte-for-byte the
pre-SPEC-068 shape). A set is admitted only when every field its scheme requires
is a non-empty string; an unknown scheme or a missing field is ignored with a
warning (fail-closed), never admitted half-formed. The file reloads on mtime
change, so rotating a secret needs no gateway restart.

```json
{
  "acme-admin": {"username": "admin", "password": "..."},
  "snow-read":  {"scheme": "bearer", "token": "..."},
  "snow-oauth": {"scheme": "oauth2_client_credentials",
                 "token_url": "https://.../oauth_token.do",
                 "client_id": "...", "client_secret": "...",
                 "scope": "...", "client_auth": "client_secret_basic"}
}
```

| `scheme` | Required | Optional | Resolves to |
|---|---|---|---|
| `basic` (default) | `username`, `password` | — | `httpx.BasicAuth`, or a Playwright `fill` for `web.fill_credential` |
| `bearer` | `token` | — | `Authorization: Bearer <token>` |
| `oauth2_client_credentials` | `token_url`, `client_id`, `client_secret` | `scope`, `audience`, `resource`, `client_auth` | a gateway-acquired token, then `Authorization: Bearer <token>` |

`client_auth` is `client_secret_basic` (default — the client id/secret ride the
token request's `Authorization` header) or `client_secret_post` (they ride the
form body). The acquired OAuth2 token is held **in memory only** — never on
disk, in a result, an evidence field, audit, or a log line — cached per set name
and refreshed on near-expiry. `web.fill_credential` resolves `basic` sets only;
any other scheme fails closed with `CREDENTIAL_SET_NOT_FOUND`.

**Provisioning invariants (SPEC-068 R-5).** The extension rides the *existing*
file / secret / sync model — no new secret mechanism and no new mandatory env
var — and is **inert until a non-`basic` set is provisioned**: with only `basic`
sets (the dev default), behavior is byte-identical to before. A credential or
config failure on any scheme is a structured `CREDENTIAL_ACQUISITION_FAILED`
gateway error and **never** falls back to an unauthenticated call. Because
`sync-browser-credentials.sh` derives the sample app's `ACME_ADMIN_PASSWORD`
from the file's `acme-admin` entry, an operator supplying their own file must
still include a `basic` `acme-admin` set or the script fails closed. A dedicated
sync/secret for a real non-sample target is **optional**, owned by the consuming
pilot (SPEC-067), not by this substrate.

### Delegated custody lifecycle (SPEC-070 foundation)

`oauth2_authorization_code` now has **default-off acquisition and authorization routing in
the working tree**. It still cannot fill browser credentials. A valid set alone does not enable
HTTP/MCP acquisition: the custody, verified-human, and workload-trust gates must be satisfied.
The challenge producer, bounded kernel stop, durable `authorization_required` evidence, portal
clean return, authorization cards/Continue, and provisioning tooling are implemented. Development
acceptance is recorded in the [SPEC-070 matrix](../specs/SPEC-070-outbound-user-delegated-identity/tasks.md#acceptance-to-test-matrix),
including real-TLS runtime/edge and Postgres multiprocess proofs plus rendered-DOM portal tests.
Real-browser screenshots and actual AAP qualification remain outstanding; this is unreleased,
default-off code, not a deployed feature. Existing Basic, bearer, and client-credentials behavior
is unchanged. See the
[complete delegated field/key contract](configuration-reference.md#delegated-custody-foundation-spec-070-not-enabled)
and [browser handoff configuration](configuration-reference.md#delegated-browser-handoff-spec-070-default-off).
No deployed workflow or AAP compatibility is claimed.

The internal Postgres primitives implement:

- AES-256-GCM envelopes with fresh 96-bit nonces, bound to purpose/version, recovery epoch,
  owner namespace/subject, target/set, configuration generation, credential epoch, granted
  scopes, and target account. Durable PKCE envelopes also bind challenge/routing/expiry.
  Refresh credentials and PKCE are encrypted; start/state/operation capabilities are hashed.
  Access tokens and authorization codes have no database columns or generic payload fields.
- Insert-only challenges, one live start handle, and atomic browser-verified start consumption
  with hash-only state plus encrypted PKCE preparation. No provider URL is constructed until the
  preparation commit is acknowledged. Encryption/pre-commit failure leaves the start unchanged;
  a committed start stays spent after acknowledgment/response loss and cannot yield another URL.
  This is not grant publication or revocation, and it needs no migration beyond custody v3.
  Single-use callback claims commit before provider exchange; database time enforces expiry.
  The memory routing backend uses monotonic deadlines and is single-process development/test
  only; it cannot manufacture an authorized result. Terminal routing records are retained
  for owner-only reads and reclaimed in bounded batches after expiry plus 300 seconds.
- Refresh single-flight: a committed in-flight epoch removes reusable refresh ciphertext
  before the winner receives the old secret. No database transaction spans provider I/O.
  Abandoned claims/lost provider responses require reauthorization; no retry or takeover.
- **Publication contract approved 2026-10-24:** encrypted staging is unusable. Only the live
  worker holding the unpersisted publication capability after acknowledged staging can
  attempt publication. A second transaction rechecks configuration, keys, identity linkage,
  epochs, lifetime, and cancellation before atomically activating the grant and authorization
  status. Committed publication survives a lost final response or commit acknowledgment.
  The uncertain caller releases no token; fresh authoritative reads may discover the grant.
  Cleanup only quarantines unpublished state and cannot undo a newer or published grant.
- Local revoke advances the credential epoch, clears ciphertext, and burns pending claims
  without needing keys or a readable configuration. Its result is
  `local_revoked_remote_unconfirmed`; no provider revocation HTTP call exists here.
  Each later checkout checks Postgres and local snapshots; there is no positive generation
  cache. This cannot cancel already-dispatched target requests.

**Operator procedures (internal primitives, not production enablement):**

1. Use the explicit `migrate_custody` operation with a separate migration identity; runtime
   now requires schema version **3** and never performs DDL. The v1→v2 upgrade fences legacy
   unpublished credential attempts; v2→v3 burns pending prototype transactions whose verifier
   lacks the new browser binding, while preserving published grants. No production migration
   has been performed. Runtime has DML only on configurations, credentials, transactions,
   and transaction secrets;
   SELECT on schema version/key policy; and `UPDATE(singleton)` on key policy solely for row
   locking. It cannot alter policy values, migrate tables, or read unrelated application data.
   Key rotation/recovery require an operator identity. The disposable proof exercises this
   separation, and the two least-privilege roles, mounts, and network policy now ship as the
   disabled-by-default `delegated-dev` overlay plus `sync-custody-db.sh` (see
   [Delegated provisioning + operator CLI](#delegated-provisioning--operator-cli-spec-070-disabled-by-default)
   below); integrated runtime/browser acceptance remains pending.
2. Replace/reactivate a configuration with a strictly higher revision, including when its
   administered mapping changes. Same-revision changed content invalidates the generation;
   restoration does not revive grants. Require fresh user authorization. Do not reset registry
   revisions or remove tombstones to force reuse.
3. For encryption rotation, distribute a keyring retaining old decryption versions, then use
   `rotate_key(expected_key_id)` with operator privileges to advance authoritative write policy.
   Run per-set `reencrypt(limit=...)` in batches of 1–1000 (default 100), covering active refresh
   and pending PKCE envelopes. Stale mounts cannot write the retired version. Retain old keys
   until all relevant rows are migrated and staged/expired transactions are invalidated or no
   longer publishable; removing a needed key fails closed, never revives a revoked row.
4. For backup recovery, keep delegation disabled and workers stopped. Restore the database
   while fenced; supply a **new independently managed recovery epoch** through the key mount.
   Run `recover_custody(expected_epoch=...)` with the operator identity, invalidating all old
   generations/grants/pending secrets. Previously recorded epochs cannot be reused. Mount the
   new epoch everywhere, advance configuration revisions, and require fresh authorization.
   Re-enable only through the later reviewed provisioning workflow and DI-070 target gate.
   A complete database-and-key rollback cannot detect itself; external epoch custody and the
   disabled restore procedure are essential, not an automatic rollback detector.

`make delegated-custody-test` is mandatory in root `make verify`. It uses generated test keys,
a unique loopback-only disposable Postgres, a restricted runtime role, spawned worker races,
process termination, and a commit-acknowledgment fault proxy. It accepts no external database
input and does not skip when Docker is missing. This proves custody/state transitions, not
provider identity verification, end-to-end OAuth, audit attribution, or production readiness.
**AAP compatibility unverified.**

### Delegated provisioning + operator CLI (SPEC-070; disabled by default)

These are the operator entry points added for the delegated runtime. **None of them enables
delegation**: every `GATEWAY_DELEGATED_*_ENABLED` gate stays `false` until an operator provisions
the keyring, the administered config + mapping, and a real OAuth target, then flips a gate and
redeploys the opt-in overlay. Nothing here has been run against a live target or a real AAP.

**Backend operator CLI** — `python -m tool_gateway.services.custody_cli`. It accepts secret
**file paths** (`--dsn-file`, `--keyring-file`, `--refresh-token-file`), never DSN/token literals;
argparse abbreviation is disabled on every subcommand, so a `--dsn` or `--refresh-token` literal is
**rejected**, not silently accepted as a prefix of the `*-file` option. There is **no enrollment and
no manual-user-token command** — a durable credential is only ever produced by a real user
authorization through the browser handoff. Subcommands:

- `migrate --dsn-file --keyring-file` — explicit schema migration (custody **v3**) under the
  operator role; the runtime never performs DDL.
- `readiness` / `status` — bounded readiness probe (no mutation).
- `revoke --owner-namespace --owner-sub` — **local revoke commits first**: it advances the
  credential epoch, clears ciphertext, and burns pending claims without needing keys or a readable
  configuration, and invalidates the next cache check across replicas (there is no positive
  generation cache). Result: `local_revoked_remote_unconfirmed`.
- `remote-revoke …` — at most **one** configured remote revocation attempt, using a separately
  obtained, fenced **memory-only** refresh credential. Remote failure **never** rolls back the local
  revocation. A missing revocation endpoint or token yields an explicit remote-unconfirmed status.
  An uncertain remote operation is **never retried automatically**.
- `rotate-key --expected-key-id` — advance the authoritative write policy (operator role), after
  distributing a keyring that retains the old decryption versions.
- `reencrypt --limit N` — bounded re-encryption in batches of 1–1000 (default 100); out-of-range
  fails closed (`invalid_batch`).
- `recover --expected-epoch` — externally fenced recovery; invalidates all old
  generations/grants/pending secrets. A previous epoch cannot be reused.
- `validate-config --config-file --set-id --callback` — the **same** validation authority the
  runtime uses (`load_snapshot`); the provisioning scripts call it before any mutation, so shell
  never re-implements validation.

**Provisioning scripts** (`shared/platform-ops/gitops/`):

- `sync-custody-db.sh [namespace]` — creates the `custody` database idempotently and the two
  SEPARATE least-privilege roles, runs `custody_cli migrate` as `custody_operator` (out of cluster,
  over `CUSTODY_PG_HOST`, default a `svc/postgres` port-forward), applies the runtime grants AFTER
  migrate, then writes the runtime DSN, admin DSN, and keyring secrets. Requires
  `CUSTODY_KEYRING_FILE`; `SKIP_CUSTODY_DB=true` skips it. Passwords are generated at deploy time
  (or reused from the existing secret so a re-run never rotates a live password), handed to `psql`
  through the environment, and delivered `--from-file` from 0600 temp files — never argv, never
  committed, never logged.
- `sync-browser-credentials.sh [--validate-only] [namespace]` — extends the existing browser/machine
  provisioning with the administered delegated config + mapping. It **validates before any
  mutation** (a read-only browser-file check plus `custody_cli validate-config`); a refusal prints
  `REFUSED: … NO secret was created and NO rollout occurred` and exits non-zero with delegation left
  disabled. `--validate-only` (or `VALIDATE_ONLY=true`) validates every supplied input and exits 0
  with **no** cluster change. The live delegated-secret path (`tool-gateway-delegated-config`,
  `--from-file` for both the config and the mapping) is a separate, deliberate operator action.

**Least-privilege database roles** (plan line 166): the send path connects as `custody_runtime` —
`USAGE` on `gateway_custody`; `SELECT` on `schema_version`/`key_policy`; `UPDATE (singleton)` on
`key_policy` (row-lock only, no value authority); `SELECT/INSERT/UPDATE/DELETE` on `configurations`,
`credentials`, `transactions`, `transaction_secrets` — and is **proven denied** DDL, cross-application
reads, key-policy value changes/deletes, and version rewrites (`base/infra/custody-grants.sql`, the
committed mirror of the disposable-Postgres proof). Migration, rotation, and recovery use the
separate `custody_operator` role.

**Disabled-by-default overlay** (`runtime-profiles/delegated-dev`): a **standalone, opt-in** overlay,
deliberately NOT referenced by `dev-k8s` (so the default deploy is unchanged) and layered on the
minimal `base + default` stack where every tool connector is disabled. It holds the three gates
`false`; mounts the administered config/mapping at `/etc/luban/delegated` and the keyring at
`/etc/luban/delegated-keyring` from `optional: true` secrets (so the pod starts before provisioning);
injects the custody DSN via a `secretKeyRef` on `tool-gateway-custody-db` (never `envFrom`, never a
committed value); projects the two audience-bound workload JWTs (`luban-target-execution-handoff`,
`luban-target-authorization-handoff`, `expirationSeconds: 600`) the gateway **verifies**; and applies
the least-privilege egress NetworkPolicy (DNS, database, internal gateway, JWKS — the external target
CIDR is a commented operator placeholder, so no real target is reachable out of the box). `make
overlays` renders it without enabling a real target.

**Client-registration prerequisites** (before any of the above can authorize a real user): register a
**confidential backend client** at the target's authorization server — never a public/SPA client, never
the implicit flow, never an ID-token-only profile. Its registered redirect URI must be **exactly** the
deployment-trusted callback (path `/api/v1/targets/authorizations/callback`, no query or fragment);
enable **PKCE `S256`**; pick `client_secret_basic` or `client_secret_post` explicitly (there is no
delegated default); and ensure the authorization/token/renewal/revocation endpoints all lie within the
set's `oauth_origins` and the requested `scope` is a subset of `allowed_scopes`. The `client_secret`
is backend-only configuration in the administered file — never a tool argument, never committed.

**Offboarding** a requester is two independent operator actions, either of which suffices to stop use:
(a) **local-revoke** the owner's grant (`custody_cli revoke --owner-namespace … --owner-sub …`) —
this commits first and every later credential check across replicas rejects immediately, optionally
followed by one explicit `remote-revoke` attempt; and/or (b) **remove the owner's mapping row** by
publishing a strictly-higher `config_revision`. Removing a mapping row (or revoking) never revives a
previously revoked grant and requires fresh user authorization for any future grant. Do not lower a
registry revision or clear a tombstone to force reuse.

**Group-synchronization limits:** the identity mapping is a **static, administrator-controlled JSON
file** — there is **no** dynamic group/SCIM/directory synchronization. The gateway never polls an
identity provider for membership; a mapping change is a manual edit delivered as a new config revision
(with the propagation-delay caveat above). Consequently a user removed from an upstream group is **not**
automatically offboarded — an operator must edit the mapping and/or local-revoke as above. Mapping
equality is not production provider identity verification.

## Kubernetes Connector

The Kubernetes connector provides read-only access to pod status, events, and logs using the
official `kubernetes-client/python` library. It uses in-cluster config when running inside
Kubernetes, falling back to kubeconfig for local development.

### Activation Checklist

- [ ] **`GATEWAY_K8S_ENABLED=true`** — set in `tool-gateway/runtime-config.env`
- [ ] **`GATEWAY_K8S_NAMESPACE=<namespace>`** — default namespace for tool queries (e.g. `dev-luban-aiops`)
- [ ] **Service account** — the tool-gateway pod runs with service account `tool-gateway`
- [ ] **RBAC** — a Role and RoleBinding grant the service account read-only access to pods, pod logs, and events in the target namespace

### RBAC Configuration

The dev-k8s overlay includes the necessary RBAC resources. For a new namespace or cluster,
create:

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: tool-gateway-readonly
  namespace: <target-namespace>
rules:
  - apiGroups: [""]
    resources: ["pods", "pods/log", "events"]
    verbs: ["get", "list"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: tool-gateway-readonly
  namespace: <target-namespace>
subjects:
  - kind: ServiceAccount
    name: tool-gateway
    namespace: dev-luban-aiops
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: tool-gateway-readonly
```

### Verification

```bash
# Port-forward tool-gateway and check tool listing:
kubectl -n dev-luban-aiops port-forward service/tool-gateway 18100:8000
curl -s http://127.0.0.1:18100/api/v1/tools | jq '.[].name'
# Should include: k8s.list_pods, k8s.get_pod, k8s.get_events, k8s.get_pod_logs
```

If the K8s client is not configured (no in-cluster config or kubeconfig available), all K8s tools
return a structured `K8S_NOT_CONFIGURED` error.

## Elastic Connector

The Elastic connector provides read-only access to log search, service health metrics, and
alert listing using the official `elasticsearch` Python client. It supports API-key
authentication (preferred) or basic auth.

### Activation Checklist

- [ ] **`GATEWAY_ELASTIC_ENABLED=true`** — enable the connector
- [ ] **`GATEWAY_ELASTIC_URL=<url>`** — Elasticsearch cluster URL (e.g. `https://elastic.example.com:9243`)
- [ ] **Authentication** — provide one of:
  - `GATEWAY_ELASTIC_API_KEY=<base64-api-key>` (API key auth, preferred), or
  - `GATEWAY_ELASTIC_USERNAME=<user>` + `GATEWAY_ELASTIC_PASSWORD=<pass>` (basic auth)
- [ ] **`GATEWAY_ELASTIC_VERIFY_TLS`** — set to `false` only for self-signed certs in dev (default `true`)
- [ ] **`GATEWAY_ELASTIC_ALERTS_INDEX`** — alert index pattern (default `.alerts-*`)
- [ ] **Network reachability** — the tool-gateway pod must be able to reach the Elastic cluster

### Verification

```bash
# After enabling, check readiness:
kubectl -n dev-luban-aiops exec deployment/tool-gateway -- curl -s localhost:8000/health/ready | jq
# Should show status: ok and the expected number of tools including elastic.*

# List tools to confirm elastic tools are registered:
kubectl -n dev-luban-aiops port-forward service/tool-gateway 18100:8000
curl -s http://127.0.0.1:18100/api/v1/tools | jq '.[].name'
# Should include: elastic.search_logs, elastic.get_service_health, elastic.get_active_alerts
```

If the Elastic connector is enabled but the URL is unreachable, tools return an
`ELASTIC_CONNECTION_ERROR`. If the connector is not enabled, tools return
`ELASTIC_NOT_CONFIGURED`.

## Skills Connector

The skills connector provides read-only access to team-owned guidance through the
standalone `skills-hub` service (SPEC-014). It searches across all federated skill
sources, lists the registered catalog, and fetches full skill records. The connector
registers only when `GATEWAY_SKILLS_SERVICE_URL` is set.

Managing the skill content itself — adding, revising, and removing skills and
sources — is covered in the [Skills and Guidance Guide](skills-guide.md).

### Activation Checklist

- [ ] **skills-hub deployed** — the `skills-hub` service is running with at least one
      source configured (`SKILLS_SOURCES`) and synced (`/api/v1/skills/status`)
- [ ] **`GATEWAY_SKILLS_SERVICE_URL=<url>`** — skills-hub base URL (dev-k8s commits
      `http://skills-hub:8000`)
- [ ] **`GATEWAY_SKILLS_CLIENT_ID`** — query client id (default `tool-gateway`)
- [ ] **`GATEWAY_SKILLS_CLIENT_SECRET`** — must match the entry in the skills-hub's
      `SKILLS_QUERY_CLIENTS` registry (`skills-hub-runtime-secrets`)
- [ ] **Network reachability** — the tool-gateway pod must be able to reach skills-hub

**Provisioning shortcut (dev-k8s):** `make deploy` runs `sync-skills-secrets.sh`,
which creates the `skills` database, generates one shared query secret, and writes
both K8s secrets. Use `SKIP_SKILLS_SECRETS=true make deploy` when CI injects them.

### Verification

```bash
# Confirm the skills tools are registered:
kubectl -n dev-luban-aiops port-forward service/tool-gateway 18100:8000
curl -s http://127.0.0.1:18100/api/v1/tools | jq '.[].name'
# Should include: skills.search, skills.get, skills.list

# Confirm skills-hub synced its sources:
kubectl -n dev-luban-aiops exec deployment/skills-hub -- \
  curl -fsS http://localhost:8000/api/v1/skills/status
```

If a skill id does not exist, `skills.get` returns a structured `SKILL_NOT_FOUND`
error. If skills-hub is unreachable, the skills tools return `TOOL_EXECUTION_ERROR`.
An empty search or list result is a success (`{"matches": [], "total": 0}` /
`{"skills": [], "total": 0}`), not an error — the agent reports that no team
guidance matched.

## Incidents Connector

The incidents connector provides read-only access to tracked incidents and
their triage reports through the standalone `incident-service` product
(SPEC-015). It lets the agent ground answers in the live incident record
("what else is open?", "what did triage conclude for this incident?"). The
connector registers only when `GATEWAY_INCIDENTS_SERVICE_URL` is set. There
is deliberately no mutating incident tool — reporting and triage flow
through platform-gateway under the `incident:create` / `incident:triage`
policy actions instead.

### Activation Checklist

- [ ] **incident-service deployed** — the `incident-service` workload is
      running and ready (`/health/ready`)
- [ ] **`GATEWAY_INCIDENTS_SERVICE_URL=<url>`** — incident-service base URL
      (dev-k8s commits `http://incident-service:8000`)
- [ ] **`GATEWAY_INCIDENTS_CLIENT_ID`** — query client id (default `tool-gateway`)
- [ ] **`GATEWAY_INCIDENTS_CLIENT_SECRET`** — must match the entry in the
      incident-service's `INCIDENT_QUERY_CLIENTS` registry
      (`incident-service-runtime-secrets`)
- [ ] **Network reachability** — the tool-gateway pod must be able to reach
      incident-service

**Provisioning shortcut (dev-k8s):** `make deploy` runs
`sync-incident-secrets.sh`, which creates the `incidents` database, generates
the webhook token and one shared query secret, and writes the K8s secrets.
Use `SKIP_INCIDENT_SECRETS=true make deploy` when CI injects them.

### Verification

```bash
# Confirm the incidents tools are registered:
kubectl -n dev-luban-aiops port-forward service/tool-gateway 18100:8000
curl -s http://127.0.0.1:18100/api/v1/tools | jq '.[].name'
# Should include: incidents.list, incidents.get
```

If an incident id does not exist, `incidents.get` returns a structured
`INCIDENT_NOT_FOUND` error. If incident-service is unreachable, the incidents
tools return `TOOL_EXECUTION_ERROR`. An empty list result is a success
(`{"incidents": [], "total": 0}`), not an error.

## Ansible MCP Connector (SPEC-069/086/088)

The Ansible connector is the reference binding of the gateway's **generic,
server-agnostic MCP-ingestion adapter** (`ingestion/mcp_adapter.py`). Luban acts
as a thin MCP *client* over the official `mcp` SDK (pinned `mcp==2.3.0` in the
tool-gateway only): what to admit, the canonical tool name, the argument schema,
and the risk tier are all **gateway-owned binding config**
(`ingestion/ansible_binding.py`), never adapter code and never anything the
server advertises. Swapping the target server — the in-cluster mock (dev/CI),
`ansible/aap-mcp-server` (production AAP), or `lycorp-jp/awx-mcp` (open-source
AWX) — is an **overlay-config** change (a new `GATEWAY_ANSIBLE_MCP_URL` and,
where tool names differ, a new `server_name`/`argument_map` binding), never an
adapter-code change.

### Activation Checklist

- [ ] **`GATEWAY_ANSIBLE_MCP_ENABLED=true`** — registers the six read tools
      (base keeps it `false`; the `ansible-dev` runtime profile flips it in dev)
- [ ] **`GATEWAY_MUTATING_TOOLS_ENABLED=true`** — additionally registers the
      SPEC-086 write-tier `ansible.launch_job_template` and the SPEC-088
      check-mode preview `ansible.check_job_template` (the `mutating-dev`
      profile in dev-k8s); absent it both write tools are absent from
      discovery and invoke, and the surface stays read-only
- [ ] **`GATEWAY_ANSIBLE_MCP_TRANSPORT`** — `streamable_http` (default; a URL
      endpoint) or `stdio` (a local server process)
- [ ] **`GATEWAY_ANSIBLE_MCP_URL`** — the MCP endpoint for `streamable_http`
      (dev commits `http://ansible-mock-mcp:8000/mcp`; production AAP is
      `https://<aap-mcp-host>/mcp`)
- [ ] **`GATEWAY_ANSIBLE_MCP_COMMAND` / `_ARGS`** — for `stdio` only
- [ ] **`GATEWAY_ANSIBLE_MCP_TIMEOUT_MS`** — bounds the session read and HTTP
      client timeout (default 10000)
- [ ] **`GATEWAY_ANSIBLE_MCP_CREDENTIAL_SET`** — the named `bearer` set the
      connector presents (dev: `ansible-mock`), resolved through the SPEC-068
      credential-set seam, never an inline value
- [ ] **`GATEWAY_ANSIBLE_MCP_CREDENTIAL_SETS`** — path to the mounted
      credential-set JSON (dev:
      `/etc/luban/ansible-credentials/credential-sets.json`); falls back to
      `GATEWAY_HTTP_CREDENTIAL_SETS` then `GATEWAY_BROWSER_CREDENTIAL_SETS`
- [ ] **Network reachability** — the tool-gateway pod must reach the MCP endpoint

The endpoint, inventory source, admitted-tool list, and executable path are
**operator configuration, never model-selected**. The credential set must be a
`bearer` (or `oauth2_client_credentials`) scheme; a `basic` set has no bearer for
the MCP transport and fails closed with `CREDENTIAL_SCHEME_UNSUPPORTED` rather
than downgrading to no auth.

**Provisioning shortcut (dev-k8s):** `make deploy` applies the `ansible-dev`
runtime profile (a thin in-cluster mock MCP server + Service + NetworkPolicy) and
runs `sync-ansible-credentials.sh`, which generates one bearer and writes it to
**both** the gateway's credential-set secret
(`tool-gateway-ansible-credentials`) and the mock's bearer gate
(`ansible-mock-credentials`) so the two cannot drift. Use
`SKIP_ANSIBLE_CREDENTIALS=true make deploy` when CI injects them; absent the
secret the connector fails closed (`CREDENTIAL_SET_NOT_FOUND`) and the mock 401s
every call. Point the dev gateway at a real server with
`ANSIBLE_MCP_BEARER_TOKEN=<token>` (and a new `_URL`).

### Verification

The gated live-check asserts the whole surface end to end (it branches on the
committed enabled/disabled state, so it passes deny-by-default or live):

```bash
# Prerequisite: identity port-forward for the delegated operator token
kubectl -n dev-luban-aiops port-forward svc/identity-service 18081:8000
shared/platform-ops/e2e/ansible-mcp-check.sh

# Operator run against a deployed ansible-dev profile: turn the gated live leg
# from a skip-with-a-note into a hard failure, so a green run always proves the
# live reads rather than merely the registration and fail-closed behaviour.
STRICT_LIVE=true shared/platform-ops/e2e/ansible-mcp-check.sh
```

It proves: unauthenticated callers rejected (401); when disabled, no `ansible.*`
tool and `TOOL_NOT_FOUND` on invoke; when enabled, the six read tools present at
`risk_level=read` plus — only when `GATEWAY_MUTATING_TOOLS_ENABLED=true` — the
SPEC-086 launch at `risk_level=write` (absent in the read posture), with **no
other mutating verb admitted**; a non-admitted verb (the still-denied workflow
launch) and a missing parameter fail closed with no server contact, and with
mutating enabled the launch invoked with no parameters returns
`INVALID_PARAMETERS` — proving registration **without ever dispatching a
runbook**. The live reads project the
target's inventory/hosts/templates/job/stdout (gated on reachability, else a
clean fail-closed code — and under `STRICT_LIVE=true` a skip *is* a failure), and
the bearer never appears in any tool result. `make e2e` deliberately runs it
**without** `STRICT_LIVE`: OQ-5 requires CI to pass with no live external call,
so projection against a real MCP server is covered in CI by the in-process
Layer-2 wire test
(`products/tool-gateway/tests/test_ansible_mcp_streamable_http.py`). To list
the tools directly:

```bash
kubectl -n dev-luban-aiops exec deployment/tool-gateway -c tool-gateway -- \
  curl -fsS -H "Authorization: Bearer $TOKEN" http://localhost:8000/api/v2/tools
# Should include the six ansible.* read tools when enabled, plus
# ansible.launch_job_template and ansible.check_job_template when mutating
# tools are also enabled
```

**Fail-closed error codes:** `TOOL_NOT_FOUND` (connector off, or a verb outside
the allowlist), `INVALID_PARAMETERS` (gateway-owned schema rejection, before any
session opens), `CREDENTIAL_SET_NOT_FOUND` / `CREDENTIAL_SCHEME_UNSUPPORTED`
(credential resolution), `MCP_SDK_UNAVAILABLE` (the `mcp` SDK is absent),
`MCP_TRANSPORT_ERROR` (unreachable/timeout/401), and `MCP_TOOL_ERROR` (the server
reported a tool error). `MCP_SDK_UNAVAILABLE` and `MCP_TRANSPORT_ERROR` are
audited with `failure_class=target_unavailable` (SPEC-069 R-5), distinct from a
policy denial; every call is audited with `target_identity_mode=acting_service`
(R-4) — the target is addressed with the acting service's credential, not the
requesting user's delegated identity (per-user target RBAC is SPEC-070's seam).

### Operator Validation Against Real AAP (read-only, outside CI)

CI makes **no live external call** (OQ-5) and never contacts a licensed AAP; the
in-cluster thin mock stands in for it, and the deployed wire path is proven by
the in-process Layer-2 test
(`products/tool-gateway/tests/test_ansible_mcp_streamable_http.py`). Validating
against a **real** AAP is an operator step, run out-of-band:

1. **Provenance.** Deploy Red Hat's `ansible/aap-mcp-server` (Apache-2.0;
   Node.js 22; streamable-HTTP at `/mcp` + `Authorization: Bearer`) against the
   licensed AAP controller, per its upstream README. Record the pinned version
   and license in the SPEC-069 supply-chain note before relying on it.
2. **Read-only mode.** Configure the server and the AAP service account so only
   read operations are reachable, and keep `GATEWAY_MUTATING_TOOLS_ENABLED=false`
   for the validation run so the SPEC-086 launch tool never registers.
   Defense-in-depth: the gateway's allowlist admits exactly one mutating
   operation (the job-template launch) and only under that flag — workflow
   launch and project update are never admitted regardless. A live **write**
   against a real AAP under `acting_service` is not a supported posture; the
   production user-delegated write path is gated on SPEC-070/DI-070.
3. **Confirm operationIds and argument names.** The binding's `server_name`
   values follow AAP's published `controller.*` OpenAPI operationIds. Against the
   live server, confirm each admitted tool's `inputSchema` matches the binding's
   argument names; where one differs, carry it as an `argument_map` entry
   (config) — never an adapter-code change.
4. **Point the gateway at it.** Set `GATEWAY_ANSIBLE_MCP_URL` to the AAP MCP
   endpoint and provision a `bearer` credential set for the read-only service
   account (`ANSIBLE_MCP_BEARER_TOKEN=<token> sync-ansible-credentials.sh`, or an
   operator-managed credential-set secret). The token rides an httpx header only
   — never a URL, result, evidence field, or log line.
5. **Run the live-check.** `ansible-mcp-check.sh` exercises the same six reads
   against the real server. Its expected topology is parameterised: by default
   every value is the in-cluster mock's (`demo`, `mock-host-01`/`mock-host-02`,
   `Deploy App`, job `1` `successful`), which is what `make e2e` runs. Against real
   AAP set `LIVE_TARGET=true` and supply all six `EXPECT_*` knobs —
   `EXPECT_INVENTORY_NAME`, `EXPECT_INVENTORY_HOSTS` (comma-separated),
   `EXPECT_JOB_TEMPLATE_NAME`, `EXPECT_JOB_ID`, `EXPECT_JOB_STATUS`,
   `EXPECT_STDOUT_MARKER` — plus `REDACTION_SECRETS_FILE`. The script refuses to
   start until every one is set explicitly, because a value left on its mock default
   would make the run assert canned data against your server and report it as a live
   pass. `LIVE_TARGET=true` implies `STRICT_LIVE=true` and switches the redaction
   leg from the mock's bearer to your own literals. Keep any live run out of
   `make e2e`: CI makes no live external call (OQ-5).
6. **Audit.** Confirm each read audits `target_system=ansible`,
   `target_identity_mode=acting_service`, and — on any unreachable-target fault —
   `failure_class=target_unavailable`.

**Open-source AWX alternative.** `lycorp-jp/awx-mcp` (Apache-2.0; Python
3.10+/`uvx`; STDIO, SSE, or streamable-HTTP) exposes a real AWX with a native
`AWX_MCP_READ_ONLY=true`. Bind it the same way — a new `_URL` (or `_COMMAND` for
stdio) and, where its tool names differ from the `controller.*` convention, a new
`server_name`/`argument_map`. This is the recorded path for validating against a
real open-source control plane without an AAP license.

**Dropped at the R-6 supply-chain review.** The Stage-0 pick
`SurgeX-Labs/awx-mcp-server` was **not** used: it is stdio-only MCP (its network
mode is a non-MCP REST API), declares no license, and pins `mcp>=1.0.0` against
this gateway's `mcp==2.3.0`.

## ServiceNow Connector (SPEC-067)

The ServiceNow connector is a **native REST/Table-API binding**
(`ingestion/servicenow_native.py`), not an MCP-adapter binding: Stage-0
verification (2026-10-19) on the operator's PDI (`dev417985`) found ServiceNow's
own MCP server unprovisioned, tripping the OQ-3 REST fallback. It is a GET-only
client over `{base}/api/now/table/{table}[/{sys_id}]` with a single transport call
site. What to admit, the canonical tool name, the fixed table, the field
projection, the argument schema, and the risk tier are all **gateway-owned binding
config** (`ingestion/servicenow_binding.py`), never anything the target returns.
Swapping the target instance — the in-cluster mock (dev/CI) or a real PDI — is an
**overlay-config** change (a new `GATEWAY_SERVICENOW_BASE_URL` + credential set),
never a connector-code change.

### Activation Checklist

- [ ] **`GATEWAY_SERVICENOW_ENABLED=true`** — registers the six read tools (the
      code default is `false`; the `servicenow-dev` runtime profile flips it in dev)
- [ ] **`GATEWAY_SERVICENOW_BASE_URL`** — the Table-API base (dev commits
      `http://servicenow-mock-table-api:8000`; a real instance is
      `https://<instance>.service-now.com`)
- [ ] **`GATEWAY_SERVICENOW_TIMEOUT_MS`** — bounds the HTTP client timeout
      (default 10000)
- [ ] **`GATEWAY_SERVICENOW_CREDENTIAL_SET`** — the named
      `oauth2_client_credentials` set the connector presents (dev:
      `servicenow-mock`), resolved through the SPEC-068 credential-set seam, never
      an inline value
- [ ] **`GATEWAY_SERVICENOW_CREDENTIAL_SETS`** — path to the mounted
      credential-set JSON (dev:
      `/etc/luban/servicenow-credentials/credential-sets.json`)
- [ ] **Network reachability** — the tool-gateway pod must reach the Table-API base

The base URL, admitted-tool list, fixed tables, and field projections are
**operator configuration, never model-selected**. The credential set must be an
`oauth2_client_credentials` scheme (OQ-1); the acquired bearer rides an outbound
`Authorization` header only — never a URL, result, evidence field, or log line.

**Provisioning shortcut (dev-k8s):** `make deploy` applies the `servicenow-dev`
runtime profile (a thin in-cluster mock Table-API + `/oauth_token.do` responder +
Service + NetworkPolicy, reusing the tool-gateway image) and runs
`sync-servicenow-credentials.sh`, which generates one credential and writes it to
**both** the gateway's credential-set secret
(`tool-gateway-servicenow-credentials`) and the mock's OAuth/bearer gate
(`servicenow-mock-credentials`) so the two cannot drift. Use
`SKIP_SERVICENOW_CREDENTIALS=true make deploy` when CI injects them; absent the
secret the connector fails closed (`CREDENTIAL_SET_NOT_FOUND`) and the mock 401s
every call. Point the dev gateway at a real instance with
`SERVICENOW_CLIENT_ID` / `SERVICENOW_CLIENT_SECRET` / `SERVICENOW_TOKEN_URL`
overrides (and a new `_BASE_URL`).

### Verification

The gated live-check asserts the whole surface end to end (it branches on the
committed enabled/disabled state, so it passes deny-by-default or live):

```bash
# Prerequisite: identity port-forward for the delegated operator token
kubectl -n dev-luban-aiops port-forward svc/identity-service 18081:8000
shared/platform-ops/e2e/servicenow-check.sh

# Operator run against a deployed servicenow-dev profile: turn the gated live leg
# from a skip-with-a-note into a hard failure, so a green run always proves the
# live reads rather than merely the registration and fail-closed behaviour.
STRICT_LIVE=true shared/platform-ops/e2e/servicenow-check.sh
```

It proves: when disabled, no `servicenow.*` tool and `TOOL_NOT_FOUND` on invoke;
when enabled, the six read tools present at `risk_level=read` with **no write verb
admitted**, a denied/deferred name (`servicenow.incident.update`,
`servicenow.problem.get`) and a missing/malformed `sys_id` fail closed with no
target contact, the live reads project the target's incident/change/user/CI
records (gated on reachability, else a clean fail-closed code — and under
`STRICT_LIVE=true` a skip *is* a failure), the `sys_user` read strips
`password`/`user_password`, and the client-secret/access-token never appears in
any tool result. Run bare, all of that holds **against the in-cluster mock**: every
record assertion defaults to the mock's canned data, so a default run is a
wire-path and fail-closed-behaviour test, not a live-target test. `make e2e`
deliberately runs it **without** `STRICT_LIVE`: OQ-5 requires CI to pass with no
live external call. Against a real tenant the same script takes `LIVE_TARGET=true`
plus the four `SERVICENOW_*_SYS_ID`s, the four `EXPECT_*` values and a
`REDACTION_SECRETS_FILE`, and refuses to start until all nine are set explicitly —
see §5.1 of the
[ServiceNow Live Integration Guide](servicenow-integration.md).

To list the tools directly:

```bash
kubectl -n dev-luban-aiops exec deployment/tool-gateway -c tool-gateway -- \
  curl -fsS -H "Authorization: Bearer $TOKEN" http://localhost:8000/api/v2/tools
# Should include the six servicenow.* read tools when enabled
```

**Fail-closed error codes:** `TOOL_NOT_FOUND` (connector off, or a name outside
the allowlist), `INVALID_PARAMETERS` (connector-side validation — a missing or
non-32-hex `sys_id`, a non-integer or sub-1 `limit` — before any request; a
`limit` above 100 is silently clamped to 100 rather than rejected),
`SERVICENOW_NOT_CONFIGURED` / `SERVICENOW_INVALID_BASE_URL` (config),
`CREDENTIAL_SET_NOT_FOUND` / `CREDENTIAL_ACQUISITION_FAILED` (credential
resolution — an unknown `scheme` is dropped at parse time, so a mistyped scheme
surfaces as `CREDENTIAL_SET_NOT_FOUND`; `CREDENTIAL_SCHEME_UNSUPPORTED` is the
MCP adapter's code and this native path does not emit it),
`SERVICENOW_TIMEOUT` / `SERVICENOW_UNREACHABLE` (transport),
`SERVICENOW_UPSTREAM_ERROR` (a 4xx/5xx fact), and `SERVICENOW_RESPONSE_INVALID`
(a non-JSON body). `SERVICENOW_TIMEOUT` and `SERVICENOW_UNREACHABLE` are audited
with `failure_class=target_unavailable` (SPEC-067 R-5), distinct from a policy
denial and from an upstream error; every call is audited with
`target_system=servicenow` and `target_identity_mode=acting_service` (R-4) — the
target is addressed with the acting service's credential, not the requesting
user's delegated identity (per-user target RBAC is SPEC-070's seam).

### Operator Validation Against a Real PDI (read-only, outside CI)

CI makes **no live external call** (OQ-5); the in-cluster thin mock stands in for
a real instance. Validating against a **real** ServiceNow PDI is an operator step,
run out-of-band. The five steps below are the short form; the
[ServiceNow Live Integration Guide](servicenow-integration.md) is the expanded
runbook — it adds the tenant-side field values, both OAuth-administration
generations, the credential-custody rules, a pre-flight credential smoke test,
the live-data legs and the two run modes of the shipped live-check (run bare,
**all** of its `[5/6]` record assertions are mock-canned — on the `list` legs as
well as the `get` legs — so against a real tenant that leg fails by design and
`STRICT_LIVE=true` cannot go green; `LIVE_TARGET=true` with all nine knobs
supplied explicitly is what turns all six legs into live evidence), the restore
procedure, and day-2 operations:

1. **Least-privilege service account.** Create a dedicated read-only integration
   user and an OAuth2 `client_credentials` client scoped to the four tables
   (`incident`, `change_request`, `sys_user`, `cmdb_ci`) with **read** ACLs only.
2. **Point the gateway at it.** Set `GATEWAY_SERVICENOW_BASE_URL` to
   `https://<instance>.service-now.com` and provision an
   `oauth2_client_credentials` set (`token_url` =
   `https://<instance>.service-now.com/oauth_token.do`, plus `client_id` /
   `client_secret`) via `sync-servicenow-credentials.sh` overrides or an
   operator-managed credential-set secret. The acquired token rides an httpx
   header only — never a URL, result, evidence field, or log line.
3. **Confirm the field allowlists.** The binding's per-table projections follow
   the documented Table-API columns; against the live instance, confirm each
   admitted tool's returned columns match the binding's allowlist and that no
   secret-bearing column is present. Where a column must be renamed or added,
   edit `servicenow_binding.py` as config — never a connector-code change.
4. **Drive the six reads live.** `servicenow-check.sh` is the instrument: run it
   with `LIVE_TARGET=true` and all nine knobs supplied (the four
   `SERVICENOW_*_SYS_ID`s, the four `EXPECT_*` values, `REDACTION_SECRETS_FILE`),
   which drives `list` per table then `get` on your real `sys_id`s, confirming real
   data comes back, the `sys_user` read strips credential columns, and no write verb
   is admitted. Run bare it asserts the mock's canned records instead, so its
   `[5/6]` leg fails against a real tenant by design — use it then only for the
   target-agnostic legs (`[1/6]`–`[4/6]`). The expanded guide carries the exact
   knobs, the projection and hygiene checks no mode covers, and the audit query.
5. **Audit.** Confirm each read audits `target_system=servicenow`,
   `target_identity_mode=acting_service`, and — on any unreachable-target fault —
   `failure_class=target_unavailable`.

**Executed 2026-10-22 on `dev417985` — PASSED.** All five steps above were run
against the real PDI (step 4 as a private variant with real sys_ids substituted,
never as a change to the committed script): the six read tools returned real
records (list+get per table), the
`sys_user` projection stripped `password`/`user_password` on live data, fail-closed
negatives held, no credential literal appeared in any tool result or gateway log,
and every call was durably audited with `target_system=servicenow` +
`target_identity_mode=acting_service`. Afterwards the cluster was restored to the
committed mock state (re-run `sync-servicenow-credentials.sh` without overrides and
repoint `GATEWAY_SERVICENOW_BASE_URL` back to the mock).

That run predates the script's parameterisation, so the private variant it needed
is now unnecessary: `LIVE_TARGET=true` supplies real `sys_id`s and expectations to
the *committed* script directly (step 4), which is the point of the knobs — a
forked check script is how a mock-bound leg came to be reported as a live pass.

**Provisioning notes for the Australia-generation PDI (amend steps 1–2 above):**

- The legacy "OAuth API Provider Client" (`oauth_configuration`) model no longer
  exists. Create the integration under **System OAuth → Application Registry** via
  the **Machine Identity Console** → *New integration* → **OAuth – Client
  credentials grant**; bind the existing machine-identity user (Identity type =
  Machine) in the *OAuth application user* field. This flow requires the platform
  property `glide.oauth.inbound.client.credential.grant_type.enabled=true`.
- The only selectable auth scope is the broad `useraccount` ("full access to all
  REST APIs"); actual access stays bounded by the bound user's ACLs plus the
  gateway-side admission allowlist.
- Client IDs are auto-generated (not settable); the auto-generated client secret
  should be copied by the operator directly into the local override env — never
  through chat or CI logs.
- No stock read-only role exists on a hardened PDI (`itil_read_only`/`readonly`
  absent), and Deny-Unless hardening ACLs gate ACL administration behind
  `security_admin` and harden `change_request`/`cmdb_ci` reads. On `dev417985` the
  operator accepted granting **`itil`** to the dedicated integration user as a
  deliberate deviation from the least-privilege ideal; a properly ACL-hardened
  production tenant should still follow step 1 as written.

Both access postures and both OAuth-administration generations are walked through
field by field in the
[ServiceNow Live Integration Guide](servicenow-integration.md#3-provision-the-servicenow-side).

**No ServiceNow MCP server.** Stage-0 (2026-10-19) confirmed the PDI does not
expose ServiceNow's own MCP server (AI Platform / AI Agent Studio / AI Control
Tower unprovisioned). Should a future instance expose one, the generic
server-agnostic MCP adapter (SPEC-069) is the reuse path — a new binding, not a
connector rewrite.

## Output Redaction

All tool results pass through a redaction engine before being returned to the agent and
recorded in the audit log. The engine replaces credential-shaped content with `[REDACTED]`:

| Pattern | What It Catches |
|---|---|
| JWT tokens | `eyJ...` base64-encoded tokens |
| Bearer/Basic values | `Authorization: Bearer <token>`, `Basic <credentials>` |
| PEM private keys | `-----BEGIN ... PRIVATE KEY-----` blocks |
| AWS access keys | Strings starting with `AKIA` |
| Sensitive field values | Case-insensitive key match for `password`, `secret`, `token`, `api_key`, and similar |

**Fail-closed:** if the fraction of redacted content exceeds
`GATEWAY_REDACTION_OVERFLOW_FRACTION` (default 20%), the entire tool output is withheld with
a `REDACTION_OVERFLOW` error. This prevents accidental credential leakage when a tool result
is predominantly secrets.

**Dev opt-out:** for debugging, set `GATEWAY_REDACTION_ENABLED=false` in
`tool-gateway/runtime-config.env`. Do not carry this into non-dev overlays.

## Audit Service Activation (SPEC-013)

The durable audit trail is delivered by the standalone `audit-service` product, not a
tool-gateway connector. Emitters (tool-gateway, platform-gateway, identity-service,
incident-service) forward audit events fire-and-forget; with no URL configured they keep
today's log-only behavior.

### Activation Checklist

- [ ] **Store backend** — `AUDIT_STORE_BACKEND=postgres` with `AUDIT_DB_URL` pointing at a
      reachable PostgreSQL (dev-k8s deploys the `postgres` StatefulSet and commits both)
- [ ] **Ingest registry** — `AUDIT_INGEST_CLIENTS=client_id=secret,...` in
      `audit-service-runtime-secrets` (one entry per emitter)
- [ ] **Emitter URLs** — `GATEWAY_AUDIT_SERVICE_URL`, `PLATFORM_GATEWAY_AUDIT_SERVICE_URL`,
      `IDENTITY_AUDIT_SERVICE_URL`, `INCIDENT_AUDIT_SERVICE_URL` (dev-k8s commits
      `http://audit-service:8000`)
- [ ] **Emitter client ids** — `GATEWAY_AUDIT_CLIENT_ID`, `PLATFORM_GATEWAY_AUDIT_CLIENT_ID`,
      `IDENTITY_AUDIT_CLIENT_ID`, `INCIDENT_AUDIT_CLIENT_ID` must match the registry entries
- [ ] **Emitter secrets** — `*_AUDIT_CLIENT_SECRET` in each emitter's `*-runtime-secrets`
      must match the secret registered for its client id
- [ ] **Retention** — `AUDIT_RETENTION_DAYS` (default 30) and `AUDIT_MAX_EVENTS`
      (default 100000) sized for the environment
- [ ] **Query access** — the policy bundle grants `audit:read` to `auditor` and
      `platform-admin` (rule `allow-auditors-audit-read`); the portal audit view is
      client-gated to the same roles

**Provisioning shortcut (dev-k8s):** `make deploy` runs `sync-audit-secrets.sh`, which
generates one shared ingest secret and writes all five K8s secrets. Use
`SKIP_AUDIT_SECRETS=true make deploy` when CI injects them.

### Verification

```bash
# Store readiness and approximate size:
kubectl -n dev-luban-aiops port-forward service/audit-service 18003:8000
curl -s http://127.0.0.1:18003/health/ready | jq

# Emitter delivery counters (result="ok" should dominate):
kubectl -n dev-luban-aiops exec deployment/tool-gateway -- curl -s localhost:8000/metrics | grep audit_emits
```

If an emitter cannot reach the audit service, delivery degrades to log-only auditing and
`audit_emits_total{result="error"}` counts the failures; the user-facing request is never
blocked. See the [Troubleshooting Guide](troubleshooting.md) for audit-specific symptoms.

## Adding a New Connector

New connectors follow the pattern established by the Kubernetes and Elastic connectors
(SPEC-007 / SPEC-011). The step-by-step contributor walkthrough — connector class, tool
definition, error envelope, configuration, wiring, authorization, deployment, and tests —
is a worked example in [Adding a Tool to the Tool Gateway](adding-a-tool.md).

In short: a connector class under `products/tool-gateway/src/tool_gateway/tools/`
registers tool classes extending `BaseTool`; configuration uses `GATEWAY_<CONNECTOR>_*`
variables in `core/config.py`; wiring is gated in `app.py`; the policy bundle governs who
may invoke the tools; and this document gains the operator activation checklist.

All tool results automatically pass through the redaction engine — no additional work is
needed for credential protection.
