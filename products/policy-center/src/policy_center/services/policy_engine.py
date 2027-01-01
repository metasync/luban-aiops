"""Deny-by-default policy evaluation for the standalone policy-center (SPEC-089 R-1).

The central PDP for first-party MCP servers: a consumer (today luban-ci-mcp)
presents a caller identity and a namespaced action, and this engine returns the
same ``policy-decision`` v2 object the gateways build in-process. Callers swap a
function call for a network call — nothing about the decision contract changes.

Lifted from ``products/platform-gateway/src/platform_gateway/services/policy_engine.py``
under the ratified copy-with-parity decision (shared-sdk extraction stays
deferred; this is the third engine copy, under the five-copy revisit trigger).
Everything from ``OUTCOME_ALLOW`` down is that module's text verbatim modulo
package/settings renames — the ``token_verifier`` parity pattern — and a diff
guard pins it (SPEC-089 R-6). The vocabulary block below is the deliberate
per-product difference, exactly as the two gateway engines own different action
vocabularies: platform-gateway serves the 26-action platform surface and skips
these delegated rules at load (amendment A-1); tool-gateway serves the
invocation surface and skips every require_approval rule (SPEC-030 R-2).

Precedence is deny > require_approval > allow; between require_approval matches
the highest priority wins and its approval block rides the decision. Unlike
tool-gateway, this engine honors require_approval: the mutating tiers park on a
distinct human approver through the policy-center approval API (R-2).
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import yaml

from policy_center.core.config import PolicyCenterSettings

LOGGER = logging.getLogger(__name__)

DEFAULT_BUNDLE_RESOURCE = "policy-default.yaml"

# Delegated first-party vocabulary (SPEC-089 R-4, OQ-3 ratified). Namespaced
# ``<consumer>:<verb>`` so a future first-party MCP server joins by adding its
# own namespace here plus its bundle rules — never by widening another
# consumer's grants. luban-ci-mcp's ``_ACTION_BY_RISK_TIER`` mapping produces
# exactly these three (read_only -> read, mutating_* -> mutate, destructive ->
# destroy, unknown tier -> destroy fail-safe).
ACTION_LUBAN_CI_READ = "luban-ci:read"
ACTION_LUBAN_CI_MUTATE = "luban-ci:mutate"
ACTION_LUBAN_CI_DESTROY = "luban-ci:destroy"
PROTECTED_ACTIONS = frozenset(
    {
        ACTION_LUBAN_CI_READ,
        ACTION_LUBAN_CI_MUTATE,
        ACTION_LUBAN_CI_DESTROY,
    }
)

# Approval semantics (SPEC-030 R-2, reused by SPEC-089 R-2): every action in
# this engine's vocabulary has a bridged enforcement path — the policy-center
# approval API — so require_approval is valid on all of them. Platform-
# vocabulary require_approval rules (e.g. tools:mutate) fall outside
# PROTECTED_ACTIONS and are skipped at load by the shared core below, logged.
APPROVAL_TIERS = frozenset({"tier_1", "tier_2"})
APPROVAL_BRIDGED_ACTIONS = PROTECTED_ACTIONS


def evaluate_delegated(
    settings: PolicyCenterSettings,
    roles: list[str],
    action: str,
    agent_role: str | None = None,
) -> PolicyDecision:
    """Evaluate within this service's delegated vocabulary (SPEC-089 A-2).

    The canonical bundle is shared, so its platform-vocabulary *allow* rules
    load on this engine too (only require_approval rules are vocabulary-skipped
    at load). Without a boundary, policy-center would answer ``allow`` for
    ``secrets:deliver`` or ``tools:mutate`` — vocabulary the gateways own and
    this service must never authorize (the SPEC-089 scope boundary). An action
    outside PROTECTED_ACTIONS is therefore denied here, before evaluation, with
    a truthful reason and empty matched_rule_ids. Fail-closed and additive: a
    future first-party consumer joins by adding its namespace to the vocabulary
    plus its bundle rules, never by widening another consumer's grants.

    The lifted core below stays pristine — this boundary is product-authored,
    so the R-6 diff guard against platform-gateway's engine still holds.
    """
    if action not in PROTECTED_ACTIONS:
        return PolicyDecision(
            decision=OUTCOME_DENY,
            matched_rule_ids=[],
            reason="action outside this service's delegated vocabulary",
            action=action,
        )
    return evaluate(settings, roles, action, agent_role)


OUTCOME_ALLOW = "allow"
OUTCOME_DENY = "deny"
OUTCOME_REQUIRE_APPROVAL = "require_approval"
VALID_OUTCOMES = frozenset({OUTCOME_ALLOW, OUTCOME_DENY, OUTCOME_REQUIRE_APPROVAL})

# SPEC-074: the closed agent-role vocabulary — an optional, additive match axis
# (policy-rule.schema.json v3 ``agent_roles_any``). It mirrors SPEC-073's
# ``AgentRole`` enum; defined locally because the gateway engines cannot import
# agent-platform's enum across the product boundary, and kept in lockstep with
# the schema enum by a contract test. Absent on a rule means unconstrained.
AGENT_ROLES = frozenset({"diagnostician", "orchestrator", "executor"})

# Module-level bundle singleton, keyed on the configured path.
_bundle: list[PolicyRule] | None = None
_bundle_version: int = 0
_configured_path: str | None = None
# SPEC-048 R-1: content fingerprint of the exact loaded bundle text,
# computed at load time — never authored in the bundle.
_bundle_hash: str = ""


class PolicyLoadError(Exception):
    """Raised when a policy bundle cannot be loaded or is invalid."""


@dataclass(frozen=True)
class ApprovalSpec:
    """Approval requirement carried by a require_approval rule (SPEC-030 R-1).

    ``allow_self_approval=None`` means the tier default applies: tier_1
    allows the session operator to confirm their own parked call,
    tier_2 forbids it.
    """

    tier: str
    decided_by_roles: tuple[str, ...]
    allow_self_approval: bool | None = None

    def effective_self_approval(self) -> bool:
        if self.allow_self_approval is not None:
            return self.allow_self_approval
        return self.tier == "tier_1"

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "tier": self.tier,
            "decided_by_roles": list(self.decided_by_roles),
        }
        if self.allow_self_approval is not None:
            payload["allow_self_approval"] = self.allow_self_approval
        return payload


@dataclass(frozen=True)
class PolicyRule:
    id: str
    priority: int
    enabled: bool
    roles_any: tuple[str, ...]
    actions_any: tuple[str, ...]
    outcome: str
    approval: ApprovalSpec | None = None
    # SPEC-074: optional agent-role axis. Empty tuple = unconstrained (matches
    # regardless of the call's agent-role), so a v2 rule is byte-identical here.
    agent_roles_any: tuple[str, ...] = ()


@dataclass(frozen=True)
class PolicyDecision:
    decision: str
    matched_rule_ids: list[str] = field(default_factory=list)
    reason: str = ""
    action: str | None = None
    subject: str | None = None
    # SPEC-030 R-1: set when decision is require_approval.
    approval: ApprovalSpec | None = None

    @property
    def approval_tier(self) -> str | None:
        return self.approval.tier if self.approval is not None else None

    def to_dict(self) -> dict[str, object]:
        """Serialize to the policy-decision.schema.json shape."""
        payload: dict[str, object] = {
            "decision": self.decision,
            "matched_rule_ids": list(self.matched_rule_ids),
            "reason": self.reason,
        }
        if self.action is not None:
            payload["action"] = self.action
        if self.subject is not None:
            payload["subject"] = self.subject
        if self.approval is not None:
            payload["approval_tier"] = self.approval.tier
            payload["approval"] = self.approval.to_dict()
        return payload


def reset_policy_state() -> None:
    """Reset module state (for tests)."""
    global _bundle, _bundle_version, _configured_path, _bundle_hash
    _bundle = None
    _bundle_version = 0
    _configured_path = None
    _bundle_hash = ""


def _packaged_bundle_text() -> str:
    return (
        resources.files("policy_center.policies")
        .joinpath(DEFAULT_BUNDLE_RESOURCE)
        .read_text(encoding="utf-8")
    )


def _parse_approval(raw_decision: dict, rule_id: str, source: str) -> ApprovalSpec:
    """Validate and build the approval block of a require_approval rule."""
    approval = raw_decision.get("approval")
    if not isinstance(approval, dict):
        raise PolicyLoadError(
            f"rule {rule_id!r} in '{source}': require_approval requires an approval block"
        )
    tier = approval.get("tier")
    if tier not in APPROVAL_TIERS:
        raise PolicyLoadError(
            f"rule {rule_id!r} in '{source}': approval.tier must be one of "
            f"{sorted(APPROVAL_TIERS)}, got {tier!r}"
        )
    deciders = approval.get("decided_by_roles")
    if (
        not isinstance(deciders, list)
        or not deciders
        or not all(isinstance(role, str) and role for role in deciders)
    ):
        raise PolicyLoadError(
            f"rule {rule_id!r} in '{source}': approval.decided_by_roles must be a "
            "non-empty list of role names"
        )
    allow_self = approval.get("allow_self_approval")
    if allow_self is not None and not isinstance(allow_self, bool):
        raise PolicyLoadError(
            f"rule {rule_id!r} in '{source}': approval.allow_self_approval must be a boolean"
        )
    if tier == "tier_2" and allow_self is True:
        raise PolicyLoadError(
            f"rule {rule_id!r} in '{source}': tier_2 approval cannot allow self-approval "
            "(self-approval is reserved for tier_1)"
        )
    return ApprovalSpec(
        tier=str(tier),
        decided_by_roles=tuple(deciders),
        allow_self_approval=allow_self,
    )


def _parse_rules(text: str, source: str) -> tuple[int, list[PolicyRule]]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PolicyLoadError(f"invalid YAML in policy bundle '{source}': {exc}") from exc

    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise PolicyLoadError(
            f"policy bundle '{source}' must be a mapping with a 'rules' list"
        )

    try:
        version = int(data.get("version", 0))
    except (TypeError, ValueError) as exc:
        raise PolicyLoadError(
            f"policy bundle '{source}' version must be an integer"
        ) from exc

    rules: list[PolicyRule] = []
    for index, raw in enumerate(data["rules"]):
        if not isinstance(raw, dict):
            raise PolicyLoadError(f"rule #{index} in '{source}' is not a mapping")
        try:
            match = raw["match"]
            decision = raw["decision"]
            rule_id = str(raw["id"])
            outcome = str(decision["outcome"])
            if outcome not in VALID_OUTCOMES:
                raise PolicyLoadError(
                    f"rule {rule_id!r} in '{source}': unknown outcome {outcome!r}"
                )
            approval: ApprovalSpec | None = None
            if outcome == OUTCOME_REQUIRE_APPROVAL:
                actions_any = tuple(match["actions_any"])
                # SPEC-089 A-1: a require_approval rule whose actions are all
                # outside this gateway's PROTECTED_ACTIONS vocabulary belongs
                # to a delegated vocabulary another engine bridges (the
                # standalone policy-center serves the namespaced first-party
                # vocabularies, e.g. luban-ci:*). Skip it at load, logged —
                # the tool-gateway SPEC-030 R-2 skip pattern applied to
                # rules this gateway can never bridge. Fail-closed: an
                # unknown action still denies by default on this engine.
                # Mixed rules (any action in-vocabulary) stay subject to the
                # strict bridged validation below — ambiguous authoring fails.
                if not (set(actions_any) & PROTECTED_ACTIONS):
                    LOGGER.info(
                        "skipping delegated-vocabulary require_approval rule",
                        extra={"rule_id": rule_id, "actions": list(actions_any)},
                    )
                    continue
                approval = _parse_approval(decision, rule_id, source)
                unbridged = set(actions_any) - APPROVAL_BRIDGED_ACTIONS
                if unbridged:
                    raise PolicyLoadError(
                        f"rule {rule_id!r} in '{source}': require_approval is only valid "
                        f"on bridged actions {sorted(APPROVAL_BRIDGED_ACTIONS)}; "
                        f"unbridged: {sorted(unbridged)}"
                    )
            elif "approval" in decision:
                raise PolicyLoadError(
                    f"rule {rule_id!r} in '{source}': approval block is only valid on "
                    "require_approval outcomes"
                )
            # SPEC-074: parse the optional agent-role axis. Absent = () =
            # unconstrained; a present value must lie in the closed vocabulary
            # (fail-closed at load, mirroring the schema enum).
            raw_agent_roles = match.get("agent_roles_any", [])
            if not isinstance(raw_agent_roles, list) or not all(
                isinstance(item, str) and item for item in raw_agent_roles
            ):
                raise PolicyLoadError(
                    f"rule {rule_id!r} in '{source}': match.agent_roles_any must be a "
                    "list of agent-role names"
                )
            unknown_agent_roles = set(raw_agent_roles) - AGENT_ROLES
            if unknown_agent_roles:
                raise PolicyLoadError(
                    f"rule {rule_id!r} in '{source}': match.agent_roles_any contains "
                    f"values outside the closed agent-role vocabulary "
                    f"{sorted(AGENT_ROLES)}: {sorted(unknown_agent_roles)}"
                )
            rules.append(
                PolicyRule(
                    id=rule_id,
                    priority=int(raw["priority"]),
                    enabled=bool(raw["enabled"]),
                    roles_any=tuple(match["roles_any"]),
                    actions_any=tuple(match["actions_any"]),
                    outcome=outcome,
                    approval=approval,
                    agent_roles_any=tuple(raw_agent_roles),
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise PolicyLoadError(
                f"rule #{index} in '{source}' is malformed: {exc}"
            ) from exc
    return version, rules


def load_bundle(settings: PolicyCenterSettings) -> list[PolicyRule]:
    """Load and cache the policy bundle.

    - POLICY_CENTER_POLICY_PATH set + valid -> load it
    - path set + missing/invalid -> raise PolicyLoadError (no silent fallback)
    - path unset -> load the packaged default bundle

    Note: tool-gateway uses GATEWAY_POLICY_PATH for its own bundle; the
    POLICY_CENTER_* knobs apply to this edge service only.
    """
    global _bundle, _bundle_version, _configured_path, _bundle_hash

    path = settings.policy_path
    if _bundle is not None and _configured_path == path:
        return _bundle

    if path:
        bundle_path = Path(path)
        if not bundle_path.is_file():
            raise PolicyLoadError(f"policy bundle not found at '{path}'")
        text = bundle_path.read_text(encoding="utf-8")
    else:
        text = _packaged_bundle_text()
    version, rules = _parse_rules(text, path or "<packaged default>")

    _bundle = rules
    _bundle_version = version
    _configured_path = path
    _bundle_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    LOGGER.info(
        "policy bundle loaded",
        extra={
            "policy_path": path or "<packaged default>",
            "rule_count": len(rules),
            "bundle_sha256": _bundle_hash,
        },
    )
    return rules


def bundle_metadata(settings: PolicyCenterSettings) -> dict[str, object]:
    """Version and provenance of the loaded bundle (SPEC-019 R-2, SPEC-048 R-1).

    Lets transparency surfaces tell a configured bundle from the packaged
    default, so policy drift and degraded loads are visible instead of
    silent. The ``sha256`` fingerprint covers the exact loaded text, so a
    live check can confirm the enforced bundle matches the intended commit.
    """
    load_bundle(settings)
    return {
        "version": _bundle_version,
        "source": "configured" if settings.policy_path else "packaged-default",
        "sha256": _bundle_hash,
    }


def evaluate(
    settings: PolicyCenterSettings,
    roles: list[str],
    action: str,
    agent_role: str | None = None,
) -> PolicyDecision:
    """Evaluate an action against the loaded bundle.

    Semantics: deny by default; explicit deny overrides require_approval and
    allow; require_approval overrides allow (safe default); higher priority
    wins within an outcome class; disabled rules are ignored (SPEC-030 R-2).

    SPEC-074: ``agent_role`` is the optional agent-role axis. It composes
    conjunctively with the human ``roles`` — a rule matches only if the
    principal holds a ``roles_any`` role AND (the rule carries no
    ``agent_roles_any``, or ``agent_role`` is one of them). A rule that sets
    ``agent_roles_any`` never matches an unscoped call (``agent_role is None``),
    so the axis is fail-closed and subtractive-only. The default ``None`` path
    is byte-identical to the pre-v3 evaluation.
    """
    rules = load_bundle(settings)
    role_set = set(roles)

    matched = [
        rule
        for rule in rules
        if rule.enabled
        and action in rule.actions_any
        and (role_set & set(rule.roles_any))
        and (
            not rule.agent_roles_any
            or (agent_role is not None and agent_role in rule.agent_roles_any)
        )
    ]

    if any(rule.outcome == OUTCOME_DENY for rule in matched):
        deny_ids = [rule.id for rule in matched if rule.outcome == OUTCOME_DENY]
        return PolicyDecision(
            decision="deny",
            matched_rule_ids=deny_ids,
            reason="explicit deny rule matched",
            action=action,
        )

    approvals = [rule for rule in matched if rule.outcome == OUTCOME_REQUIRE_APPROVAL]
    if approvals:
        best = max(approvals, key=lambda rule: rule.priority)
        return PolicyDecision(
            decision="require_approval",
            matched_rule_ids=[best.id],
            reason="approval required by policy rule",
            action=action,
            approval=best.approval,
        )

    allows = [rule for rule in matched if rule.outcome == OUTCOME_ALLOW]
    if allows:
        best = max(allows, key=lambda rule: rule.priority)
        return PolicyDecision(
            decision="allow",
            matched_rule_ids=[best.id],
            reason="allowed by policy rule",
            action=action,
        )

    return PolicyDecision(
        decision="deny",
        matched_rule_ids=[],
        reason="no matching policy rule",
        action=action,
    )
