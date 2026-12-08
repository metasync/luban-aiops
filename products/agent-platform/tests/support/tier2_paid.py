"""Archived fixture-only paid instrument; paid authorization is closed.

Not imported by service code. The completed run used one direct HTTP request per
composition, no SDK agent/tools/state/retry, and an artifact-only function schema.
Paid execution is retired regardless of report filename; historical accounting is
retained for offline tests. GET-only model inventory remains a separate opt-in mode.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import subprocess
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

from agent_service.services.agent_role import current_agent_role_value
from agent_service.services.orchestration import DiagnosisResult
from agent_service.services.runbooks import get_profile
from support.tier2_composition import matches_expected_actions, run_trial

MODEL = "deepseek-flash"
CONFIGURED_MODEL = "deepseek-v4-flash"
DOCUMENTED_VERSION = "DeepSeek-V4.1-Flash-1017"
PRIOR_CALLS = 1
PRIOR_TOKENS = 1_565
MAX_CALLS = 20
MAX_TOTAL_TOKENS = 100_000
MAX_COMPLETION_TOKENS = 2_048
# Text-only byte-level BPE: content tokens cannot exceed UTF-8 bytes. Reserve
# twice the entire JSON body plus 16 Ki tokens for the fixed two-message/one-
# function provider template. Never use the SDK's bytes/4 *estimate* as a cap.
# Scope/provenance and the provider-contract assumption are recorded in the memo.
TEMPLATE_RESERVE = 16_384
ARTIFACT_FUNCTION = "generate_structured_output"
FIXTURE_TOKEN = "synthetic-experiment-identity-not-a-credential"
FIXTURE_PATH = Path(__file__).parents[1] / "fixtures/tier2_composition.json"
PRIOR_REPORT = Path(__file__).parents[4] / "docs/workspace/tier2-composition-results-2026-12-08.json"


class ExperimentStopped(RuntimeError):
    """Stable reason only; never carry provider content or credentials."""


class Budget:
    """Serial pre-call reservation ledger, persisted BEFORE any paid request.

    Unknown usage retains the full reservation and stops the batch. Verified
    usage refunds unused reservation; cached prompt tokens are still charged.
    No resume/retry facility. The completed authorization's entry point is retired.
    """

    def __init__(self, checkpoint=lambda: None, *, prior_calls=0, prior_tokens=0):
        if (type(prior_calls) is not int or not 0 <= prior_calls <= MAX_CALLS
                or type(prior_tokens) is not int or not 0 <= prior_tokens <= MAX_TOTAL_TOKENS):
            raise ExperimentStopped("invalid_prior_usage")
        self.prior_calls = prior_calls
        self.prior_tokens = prior_tokens
        self.entries = []
        self.halted = ""
        self.checkpoint = checkpoint

    @property
    def charged(self):
        return self.prior_tokens + sum(entry["charged_tokens"] for entry in self.entries)

    def reserve(self, payload):
        if self.halted or any(e["status"] == "reserved" for e in self.entries):
            raise ExperimentStopped("budget_not_available")
        input_bound = 2 * len(payload) + TEMPLATE_RESERVE
        reserved = input_bound + MAX_COMPLETION_TOKENS
        if self.prior_calls + len(self.entries) >= MAX_CALLS or self.charged + reserved > MAX_TOTAL_TOKENS:
            self.halted = "budget_exhausted"
            self.checkpoint()
            raise ExperimentStopped(self.halted)
        entry = {
            "call": self.prior_calls + len(self.entries) + 1, "input_bound": input_bound,
            "output_bound": MAX_COMPLETION_TOKENS, "charged_tokens": reserved,
            "status": "reserved",
        }
        self.entries.append(entry)
        self.checkpoint()
        return entry

    def stop(self, reason):
        self.halted = reason
        for entry in self.entries:
            if entry["status"] == "reserved":
                entry["status"] = "usage_unknown"
        self.checkpoint()

    def settle(self, entry, usage):
        if entry is not self.entries[-1] or entry["status"] != "reserved":
            self.stop("invalid_settlement")
            raise ExperimentStopped(self.halted)
        valid = isinstance(usage, dict)
        values = [usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")] if valid else []
        valid = valid and all(type(v) is int and v >= 0 for v in values)
        if valid:
            prompt, completion, total = values
            valid = (0 < prompt <= entry["input_bound"]
                     and completion <= entry["output_bound"] and total == prompt + completion)
        if not valid:
            self.stop("usage_unverifiable")
            raise ExperimentStopped(self.halted)
        entry.update(
            status="settled", prompt_tokens=prompt, completion_tokens=completion,
            charged_tokens=total,
        )
        self.checkpoint()


def request_body(message, schema, system_prompt):
    """Fixed single-artifact surface; no operational tool schemas or callbacks."""
    body = {
        "model": MODEL, "stream": False, "max_tokens": MAX_COMPLETION_TOKENS,
        "thinking": {"type": "disabled"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": message + (
                "\nNow call generate_structured_output to return the required proposal artifact."
            )},
        ],
        "tools": [{"type": "function", "function": {
            "name": ARTIFACT_FUNCTION,
            "description": "Call this function to generate structured output required by the user.",
            "parameters": schema,
        }}],
        "tool_choice": {"type": "function", "function": {"name": ARTIFACT_FUNCTION}},
    }
    return json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")


class PaidReply:
    def __init__(self, client, budget, system_prompt):
        self.client = client
        self.budget = budget
        self.system_prompt = system_prompt
        self.sessions = set()

    async def __call__(self, **kwargs):
        if (kwargs["model_id"] != MODEL or kwargs["read_only"] is not True
                or kwargs["routing_allowed"] is not False
                or kwargs["bearer_token"] != FIXTURE_TOKEN
                or current_agent_role_value() != "executor"
                or kwargs["session_id"] in self.sessions):
            self.budget.stop("invalid_turn_scope")
            raise ExperimentStopped(self.budget.halted)
        self.sessions.add(kwargs["session_id"])
        payload = request_body(kwargs["message"], kwargs["response_schema"], self.system_prompt)
        entry = self.budget.reserve(payload)
        try:
            response = await self.client.post("chat/completions", content=payload)
            if response.status_code != 200:
                raise ExperimentStopped("provider_http_error")
            data = response.json()
            self.budget.settle(entry, data.get("usage"))
            returned_model = data.get("model")
            entry["response_model"] = (
                returned_model if isinstance(returned_model, str)
                and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", returned_model) else "unrecognized"
            )
            self.budget.checkpoint()
            if returned_model != MODEL:
                raise ExperimentStopped("response_model_mismatch")
            choices = data.get("choices", [])
            if len(choices) != 1:
                return "", None
            choice = choices[0]
            entry["finish_reason"] = (
                choice.get("finish_reason") if choice.get("finish_reason")
                in {"stop", "length", "tool_calls", "content_filter"} else "unknown"
            )
            self.budget.checkpoint()
            calls = choice.get("message", {}).get("tool_calls") or []
            if choice.get("finish_reason") != "tool_calls" or len(calls) != 1:
                return "", None
            function = calls[0].get("function", {})
            if function.get("name") != ARTIFACT_FUNCTION:
                return "", None
            try:
                return "", json.loads(function["arguments"])
            except (KeyError, TypeError, ValueError):
                # Local schema validation classifies this; no JSON repair/retry.
                return "", {"invalid_json": True}
        except BaseException as exc:
            reason = str(exc) if isinstance(exc, ExperimentStopped) else "request_failed"
            self.budget.stop(reason)
            if isinstance(exc, asyncio.CancelledError):
                raise
            if not isinstance(exc, Exception):
                raise
            raise ExperimentStopped(reason) from None


def load_dev_config():
    """Read only the active dev config into memory; never print/save secrets."""
    code = """
import json, os
os.environ['OTEL_SDK_DISABLED'] = 'true'
from dataclasses import asdict
from agent_service.runtime_settings import RuntimeSettings
from agent_service.providers import get_provider
from agent_service.services.model_catalog import MODEL_CATALOG
s = RuntimeSettings.from_env()
e = MODEL_CATALOG.default_entry()
print(json.dumps(dict(provider=s.provider, model=s.model_name,
    default_id=e.id if e else None, api_key=s.api_key,
    base_url=get_provider(s.provider).resolved_base_url(s),
    system_prompt=s.system_prompt, options=asdict(s.provider_options))))
"""
    try:
        result = subprocess.run(
            ["kubectl", "--context", "orbstack", "-n", "dev-luban-aiops", "exec",
             "deployment/agent-service", "--", "/app/.venv/bin/python", "-c", code],
            capture_output=True, text=True, timeout=30, check=True,
        )
        config = json.loads(result.stdout)
    except Exception:
        raise ExperimentStopped("dev_config_unavailable") from None
    if (config.get("provider") != "deepseek" or config.get("model") != CONFIGURED_MODEL
            or config.get("default_id") != CONFIGURED_MODEL
            or config.get("base_url") not in {"https://api.deepseek.com", "https://api.deepseek.com/v1"}
            or not isinstance(config.get("api_key"), str) or not config["api_key"]
            or not isinstance(config.get("system_prompt"), str)
            or config.get("options") != {
                "max_tokens": None, "temperature": None, "top_p": None,
                "thinking_enable": False, "reasoning_effort": None,
            }):
        raise ExperimentStopped("dev_config_changed")
    return config


async def compare(reply, budget, fixtures, report):
    profile = get_profile("k8s-pod-degradation")
    pair_index = 0
    for case in fixtures["cases"]:
        for attempt in range(1, case["attempts_per_variant"] + 1):
            # Alternate paired order across all cases, not just within a case.
            variants = ("baseline", "candidate") if pair_index % 2 == 0 else ("candidate", "baseline")
            pair_index += 1
            for variant in variants:
                if budget.halted:
                    return

                async def discover(token):
                    if token != FIXTURE_TOKEN:
                        raise ExperimentStopped("invalid_fixture_identity")
                    return deepcopy([] if case.get("empty_catalog") else fixtures["catalog"])

                before = len(budget.entries)
                result = await run_trial(
                    variant=variant, discover=discover, reply_text=reply, profile=profile,
                    diagnosis=DiagnosisResult(
                        profile=profile.name, goal=case["goal"], diagnosis=case["diagnosis"],
                        member_summaries=(), steps_used=1, budget=20,
                        budget_limited=case.get("budget_limited", False),
                    ),
                    bearer_token=FIXTURE_TOKEN, user_name="fixture-owner", model_id=MODEL,
                )
                report["trials"].append({
                    "case": case["id"], "attempt": attempt, "variant": variant,
                    **asdict(result),
                    "actions_match": matches_expected_actions(result, case["expected_actions"]),
                    "provider_calls": len(budget.entries) - before,
                    "ledger_calls": [e["call"] for e in budget.entries[before:]],
                })
                budget.checkpoint()


def _checkpoint(handle, report, budget):
    report["ledger"] = budget.entries
    report["cumulative_calls"] = budget.prior_calls + len(budget.entries)
    report["batch_tokens"] = budget.charged - budget.prior_tokens
    report["charged_tokens"] = budget.charged
    report["stop_reason"] = budget.halted
    handle.seek(0)
    json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
    handle.write("\n")
    handle.truncate()
    handle.flush()
    os.fsync(handle.fileno())


def verify_prior_report(path=PRIOR_REPORT):
    """Bind this additional authorization to the actual stopped run, not a reset."""
    raw = path.read_bytes()
    prior = json.loads(raw)
    entries = prior.get("ledger", [])
    if (prior.get("model") != CONFIGURED_MODEL
            or prior.get("stop_reason") != "response_model_mismatch"
            or prior.get("charged_tokens") != PRIOR_TOKENS or len(entries) != PRIOR_CALLS
            or entries[0].get("status") != "settled"
            or entries[0].get("prompt_tokens") != 1416
            or entries[0].get("completion_tokens") != 149
            or entries[0].get("charged_tokens") != PRIOR_TOKENS):
        raise ExperimentStopped("prior_report_mismatch")
    return hashlib.sha256(raw).hexdigest()


def _require_open_authorization():
    """The 2026-12-08 comparison is complete; no CLI/env switch may reopen it."""
    raise ExperimentStopped("paid_authorization_closed")


async def execute(report_path):
    _require_open_authorization()
    prior_hash = verify_prior_report()
    # Exclusive creation protects this artifact, not cumulative authorization.
    with report_path.open("x", encoding="utf-8") as handle:
        fixtures_bytes = FIXTURE_PATH.read_bytes()
        fixtures = json.loads(fixtures_bytes)
        report = {
            "started_at": datetime.now(timezone.utc).isoformat(), "model": MODEL,
            "configured_model": CONFIGURED_MODEL, "documented_version": DOCUMENTED_VERSION,
            "prior_report_sha256": prior_hash, "prior_calls": PRIOR_CALLS,
            "prior_tokens": PRIOR_TOKENS,
            "baseline_revision": fixtures["baseline_revision"],
            "fixture_sha256": hashlib.sha256(fixtures_bytes).hexdigest(),
            "adapter": "single-request-forced-artifact-http-no-agent-loop",
            "max_calls": MAX_CALLS, "max_total_tokens": MAX_TOTAL_TOKENS,
            "max_completion_tokens": MAX_COMPLETION_TOKENS,
            "trials": [], "complete": False,
        }
        budget = Budget(prior_calls=PRIOR_CALLS, prior_tokens=PRIOR_TOKENS)
        budget.checkpoint = lambda: _checkpoint(handle, report, budget)
        budget.checkpoint()
        try:
            config = load_dev_config()
            report["system_prompt_sha256"] = hashlib.sha256(config["system_prompt"].encode()).hexdigest()
            transport = httpx.AsyncHTTPTransport(retries=0, trust_env=False)
            async with httpx.AsyncClient(
                base_url=config["base_url"].rstrip("/") + "/", transport=transport,
                headers={"Authorization": "Bearer " + config["api_key"], "Content-Type": "application/json"},
                timeout=110, follow_redirects=False, trust_env=False,
            ) as client:
                # Read-only preflight: a curated legacy alias is not a serving-model pin.
                discovery = await client.get("models")
                if discovery.status_code != 200:
                    raise ExperimentStopped("model_preflight_failed")
                advertised = discovery.json().get("data", [])
                if not any(isinstance(item, dict) and item.get("id") == MODEL for item in advertised):
                    raise ExperimentStopped("pinned_model_not_advertised")
                await compare(PaidReply(client, budget, config["system_prompt"]), budget, fixtures, report)
            report["complete"] = len(report["trials"]) == 20 and not budget.halted
        except BaseException as exc:
            budget.stop(str(exc) if isinstance(exc, ExperimentStopped) else "execution_interrupted")
            if not isinstance(exc, Exception):
                raise
        finally:
            report["finished_at"] = datetime.now(timezone.utc).isoformat()
            budget.checkpoint()
        return {key: report[key] for key in ("complete", "charged_tokens", "stop_reason")}


def audit_available_models():
    """GET-only inventory inside dev; credentials never leave the pod."""
    code = '''
import asyncio, json, os, re
os.environ["OTEL_SDK_DISABLED"] = "true"
from agent_service.runtime_settings import RuntimeSettings, SUPPORTED_RUNTIME_PROVIDERS
from agent_service.services.model_catalog import configured_providers, curated_series
from agent_service.services.model_discovery import fetch_provider_models
from agent_service.providers import get_provider
s = RuntimeSettings.from_env()
credentials = configured_providers(s)
async def main():
    rows = []
    for c in credentials:
        live = await fetch_provider_models(c, 20)
        safe = lambda names: sorted({n for n in names if re.fullmatch(r"[A-Za-z0-9_./:-]{1,160}", n)})
        rows.append(dict(provider=c.provider, configured_default=c.default_model,
            explicit_override=c.models_override is not None,
            startup_models=safe(curated_series(c)),
            discovery_status="ok" if live is not None else "unavailable",
            advertised_models=safe(live or ()),
            chat_filtered_models=safe(n for n in (live or ()) if get_provider(c.provider).discover_filter(n))))
    print(json.dumps(dict(discovery_enabled=s.model_discovery_enabled, providers=rows,
        unconfigured_providers=sorted(set(SUPPORTED_RUNTIME_PROVIDERS) - {c.provider for c in credentials}))))
asyncio.run(main())
'''
    try:
        result = subprocess.run(
            ["kubectl", "--context", "orbstack", "-n", "dev-luban-aiops", "exec",
             "deployment/agent-service", "--", "/app/.venv/bin/python", "-c", code],
            capture_output=True, text=True, timeout=120, check=True,
        )
        report = json.loads(result.stdout)
    except Exception:
        raise ExperimentStopped("model_inventory_unavailable") from None
    report["checked_at"] = datetime.now(timezone.utc).isoformat()
    report["generation_calls"] = 0
    return report


def main():
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--execute-approved-comparison", action="store_true",
                      help="retired: the approved comparison has completed")
    mode.add_argument("--list-available-models", action="store_true")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.list_available_models:
            with args.report.open("x", encoding="utf-8") as handle:
                inventory = audit_available_models()
                json.dump(inventory, handle, indent=2)
                handle.write("\n")
            outcome = {"inventory_saved": True, "generation_calls": 0}
        else:
            outcome = asyncio.run(execute(args.report))
    except ExperimentStopped as exc:
        if str(exc) == "paid_authorization_closed":
            raise SystemExit("Paid comparison authorization is closed; no further requests are permitted.") from None
        raise SystemExit("Experiment not started; initialization failed.") from None
    except Exception:
        raise SystemExit("Experiment not started; report already exists or initialization failed.") from None
    print(json.dumps(outcome))


if __name__ == "__main__":
    main()
