# Luban AIOps workspace — master Makefile.
#
# Aggregates per-product routines (each product has its own Makefile under
# products/<name>/, built from the shared fragments in mk/) and owns the
# cross-cutting concerns: GitOps overlay checks, the verification gate, and
# the coordinated deploy pipeline.
#
# Forge-agnostic: `make verify` is the pre-commit/pre-push gate and runs the
# same checks locally and under any CI. Requires GNU make (default on macOS
# and Linux).

SHELL := /bin/sh

# Products with a Python (uv) test suite.
PYTHON_PRODUCTS := agent-platform audit-service execution-runtime identity-broker incident-service platform-gateway policy-center skills-hub tool-gateway
# Products with a container image.
IMAGE_PRODUCTS := agent-platform audit-service execution-runtime identity-broker incident-service platform-gateway policy-center skills-hub tool-gateway operator-portal

# GitOps overlays rendered as part of verification.
GITOPS_DIR := shared/platform-ops/gitops

# End-to-end demo scripts run against a deployed cluster via `make e2e`.
E2E_DIR := shared/platform-ops/e2e

# Config-as-code OpenObserve dashboards validated by `make validate-dashboards`
# (SPEC-065 R-3) — the offline analog of the `overlays` kustomize render check.
DASHBOARDS_DIR := shared/platform-ops/dashboards

# Self-contained tutorial samples; installed into the dev cluster out-of-band
# via `make deploy-samples` so the base overlay never names a sample (SPEC-050 R-11).
SAMPLES_DIR := samples
# Target namespace for cluster-facing sample helpers.
NAMESPACE ?= dev-luban-aiops

# Repo-level tooling scripts invoked by cross-cutting checks (docs hygiene, ...).
SCRIPTS_DIR := scripts

OVERLAYS := dev-k8s \
	runtime-profiles/default \
	runtime-profiles/mutating-dev \
	runtime-profiles/browser-dev \
	runtime-profiles/ansible-dev \
	runtime-profiles/servicenow-dev \
	runtime-profiles/delegated-dev

# Coordinated deploy build state (written by `make build`, read by `make deploy`).
IMAGE_STATE := $(GITOPS_DIR)/dev-k8s/.images.env

# Platform release version (semver; single source of truth is the root
# VERSION file). Prefixes the coordinated image tag and is kept in lockstep
# with every product version — enforced by `make validate-version`.
PLATFORM_VERSION := $(shell cat VERSION 2>/dev/null)

# Overridable build settings (IMAGE_PLATFORM, BASE_UV_*, kind loading, ...).
# Config lives in mk/defaults.mk; this Makefile holds processing logic.
include mk/defaults.mk

# Compute the coordinated image tag once (mirrors the former build-images.sh):
# clean tree -> <semver>-<prefix>[-<profile>]-<gitsha>;
# dirty -> ...-dirty-<timestamp>.
ifeq ($(origin IMAGE_TAG),undefined)
IMAGE_TAG := $(shell \
	base="$(if $(PLATFORM_VERSION),$(PLATFORM_VERSION)-)$(IMAGE_TAG_PREFIX)$(if $(IMAGE_TAG_PROFILE),-$(IMAGE_TAG_PROFILE),)"; \
	if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then \
		sha=`git rev-parse --short HEAD 2>/dev/null || echo manual`; \
		if [ -n "`git status --porcelain 2>/dev/null`" ]; then \
			echo "$$base-$$sha-dirty-`date +%Y%m%d%H%M%S`"; \
		else \
			echo "$$base-$$sha"; \
		fi; \
	else \
		echo "$$base-`date +%Y%m%d%H%M%S`"; \
	fi)
endif

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show available targets
	@grep -hE '^[a-zA-Z0-9_-]+:.*## ' Makefile \
		| awk 'BEGIN {FS = ":.*## "} {printf "  %-16s %s\n", $$1, $$2}'
	@echo ""
	@echo "Per-product routines: make -C products/<name> help"

# --- Per-product delegated routines -----------------------------------------

.PHONY: sync
sync: ## Install/refresh dependencies for every Python product
	@for p in $(PYTHON_PRODUCTS); do $(MAKE) -C products/$$p sync || exit 1; done

.PHONY: test
test: ## Run every product test suite
	@for p in $(PYTHON_PRODUCTS); do $(MAKE) -C products/$$p test || exit 1; done

.PHONY: lint
lint: ## Lint every product Dockerfile (hadolint; docker-run fallback)
	@for p in $(IMAGE_PRODUCTS); do $(MAKE) -C products/$$p lint || exit 1; done

.PHONY: base-images
base-images: ## Build shared base images (base-uv)
	docker build --platform $(IMAGE_PLATFORM) \
		--build-arg UV_VERSION=$(BASE_UV_UV_VERSION) \
		--build-arg PYTHON_VERSION=$(BASE_UV_PYTHON_VERSION) \
		-t $(BASE_UV_IMAGE):$(BASE_UV_TAG) shared/base-images/base-uv

.PHONY: build
build: base-images ## Build all images (coordinated tag) and write .images.env for deploy
	@for p in $(IMAGE_PRODUCTS); do $(MAKE) -C products/$$p build IMAGE_TAG=$(IMAGE_TAG) IMAGE_PLATFORM=$(IMAGE_PLATFORM) || exit 1; done
	@echo "IMAGE_TAG=$(IMAGE_TAG)" > $(IMAGE_STATE)
	@echo "AGENT_SERVICE_IMAGE=luban-aiops/agent-service:$(IMAGE_TAG)" >> $(IMAGE_STATE)
	@echo "PLATFORM_GATEWAY_IMAGE=luban-aiops/platform-gateway:$(IMAGE_TAG)" >> $(IMAGE_STATE)
	@echo "TOOL_GATEWAY_IMAGE=luban-aiops/tool-gateway:$(IMAGE_TAG)" >> $(IMAGE_STATE)
	@echo "IDENTITY_SERVICE_IMAGE=luban-aiops/identity-service:$(IMAGE_TAG)" >> $(IMAGE_STATE)
	@echo "AUDIT_SERVICE_IMAGE=luban-aiops/audit-service:$(IMAGE_TAG)" >> $(IMAGE_STATE)
	@echo "SKILLS_HUB_IMAGE=luban-aiops/skills-hub:$(IMAGE_TAG)" >> $(IMAGE_STATE)
	@echo "INCIDENT_SERVICE_IMAGE=luban-aiops/incident-service:$(IMAGE_TAG)" >> $(IMAGE_STATE)
	@echo "EXECUTION_RUNTIME_IMAGE=luban-aiops/execution-runtime:$(IMAGE_TAG)" >> $(IMAGE_STATE)
	@echo "POLICY_CENTER_IMAGE=luban-aiops/policy-center:$(IMAGE_TAG)" >> $(IMAGE_STATE)
	@echo "WEB_UI_IMAGE=luban-aiops/web-ui:$(IMAGE_TAG)" >> $(IMAGE_STATE)
	@echo "Built images with IMAGE_TAG=$(IMAGE_TAG); wrote $(IMAGE_STATE)"
	@if [ "$(AUTO_LOAD_KIND)" = "true" ]; then \
		if [ -z "$(KIND_CLUSTER_NAME)" ]; then \
			echo "KIND_CLUSTER_NAME is required when AUTO_LOAD_KIND=true" >&2; exit 1; \
		fi; \
		kind load docker-image --name "$(KIND_CLUSTER_NAME)" \
			"luban-aiops/web-ui:$(IMAGE_TAG)" \
			"luban-aiops/platform-gateway:$(IMAGE_TAG)" \
			"luban-aiops/tool-gateway:$(IMAGE_TAG)" \
			"luban-aiops/agent-service:$(IMAGE_TAG)" \
			"luban-aiops/identity-service:$(IMAGE_TAG)" \
			"luban-aiops/audit-service:$(IMAGE_TAG)" \
			"luban-aiops/skills-hub:$(IMAGE_TAG)" \
			"luban-aiops/incident-service:$(IMAGE_TAG)" \
			"luban-aiops/execution-runtime:$(IMAGE_TAG)" \
			"luban-aiops/policy-center:$(IMAGE_TAG)"; \
	fi

.PHONY: push
push: ## Push every product container image (set REGISTRY to re-tag)
	@for p in $(IMAGE_PRODUCTS); do $(MAKE) -C products/$$p push || exit 1; done

# --- Policy management ------------------------------------------------------

POLICY_CANONICAL := shared/shared-contracts/policies/policy-default.yaml
# SPEC-062 R-2: the password-strength contract is authored once beside the
# policy bundle and synced into the only consumer that reads it (tool-gateway).
PASSWORD_POLICY_CANONICAL := shared/shared-contracts/policies/password-policy.yaml
POLICY_TARGETS := \
	products/tool-gateway/src/tool_gateway/policies/policy-default.yaml \
	products/platform-gateway/src/platform_gateway/policies/policy-default.yaml \
	products/policy-center/src/policy_center/policies/policy-default.yaml \
	shared/platform-ops/gitops/dev-k8s/base/shared/policy.yaml
PASSWORD_POLICY_TARGETS := \
	products/tool-gateway/src/tool_gateway/policies/password-policy.yaml

.PHONY: sync-policy
sync-policy: ## Copy canonical policy bundles to all consumer locations
	@for t in $(POLICY_TARGETS); do \
		cp $(POLICY_CANONICAL) "$$t" && echo "synced $$t" || exit 1; \
	done
	@for t in $(PASSWORD_POLICY_TARGETS); do \
		cp $(PASSWORD_POLICY_CANONICAL) "$$t" && echo "synced $$t" || exit 1; \
	done

.PHONY: validate-policy
validate-policy: ## Validate canonical policy bundle against JSON schema
	@cd products/tool-gateway && uv run python ../../shared/shared-contracts/scripts/validate_policy.py

.PHONY: validate-policy-scenarios
validate-policy-scenarios: ## Evaluate scenario expectations against the canonical bundle (three engines)
	@cd products/platform-gateway && uv run python ../../shared/shared-contracts/scripts/validate_policy_scenarios.py --engine api
	@cd products/tool-gateway && uv run python ../../shared/shared-contracts/scripts/validate_policy_scenarios.py --engine tools
	@cd products/policy-center && uv run python ../../shared/shared-contracts/scripts/validate_policy_scenarios.py --engine policy_center

.PHONY: policy-diff
policy-diff: ## Per-(role, action) outcome report: canonical vs CANDIDATE=<path> bundle
	@if [ -z "$(CANDIDATE)" ]; then \
		echo "usage: make policy-diff CANDIDATE=<path-to-candidate-bundle>" >&2; exit 2; \
	fi
	@cd products/platform-gateway && uv run python ../../shared/shared-contracts/scripts/policy_diff.py --engine api --candidate "$(abspath $(CANDIDATE))"
	@cd products/tool-gateway && uv run python ../../shared/shared-contracts/scripts/policy_diff.py --engine tools --candidate "$(abspath $(CANDIDATE))"

.PHONY: validate-version
validate-version: ## Validate version lockstep between VERSION, products, and portal
	@cd products/tool-gateway && uv run python ../../shared/shared-contracts/scripts/validate_version.py ../..

.PHONY: validate-secret-vocabulary
validate-secret-vocabulary: ## Validate secret-literal lockstep (agent-platform / tool-gateway / skills-hub)
	@cd products/agent-platform && uv run python ../../shared/shared-contracts/scripts/validate_secret_vocabulary.py ../..

.PHONY: validate-password-policy
validate-password-policy: ## Validate the password-policy contract and pin the connector floor to it (SPEC-062 R-2)
	@cd products/tool-gateway && uv run python ../../shared/shared-contracts/scripts/validate_password_policy.py ../..

# --- Cross-cutting ----------------------------------------------------------

.PHONY: overlays
overlays: ## Render every GitOps overlay (kustomize build check)
	@for o in $(OVERLAYS); do \
		echo "==> kustomize build $$o"; \
		kustomize build --load-restrictor LoadRestrictionsNone $(GITOPS_DIR)/$$o >/dev/null || exit 1; \
	done

# SPEC-065 R-3: the config-as-code dashboards are validated offline (parse +
# envelope/panel schema + every metric reference resolves to an emitted
# OTEL_MIRROR_FAMILIES stream), so the artifact cannot silently rot between
# deploys. The live import itself is the operator/R-4 apply-dashboards.sh step.
.PHONY: validate-dashboards
validate-dashboards: ## Validate the OpenObserve dashboards are importable and reference emitted metrics (SPEC-065 R-3)
	@python3 $(DASHBOARDS_DIR)/validate_dashboards.py

# The docs/ layer is the maintained source of truth now that the IDE Repo Wiki
# cache is retired (untracked + ignored). This offline check keeps it from
# silently rotting: it fails on a broken relative link or an unindexed guide in
# the evergreen layer, and warns on frozen-spec links and hard-coded version
# literals. The tier lifecycle it enforces is defined in docs/specs/README.md.
.PHONY: docs-check
docs-check: ## Check docs hygiene: broken links + orphaned guides in the evergreen layer
	@python3 $(SCRIPTS_DIR)/docs_check.py

# SPEC-065 R-4: the observability live-check reproduces spike §6. The default
# (--local) runs the mocked-I/O pytest proof of the pipeline logic — no cluster,
# no network, no paid call — which is also collected by `make test`. LIVE=1 runs
# the read-only cluster pre-flight; LIVE=1 DRIVE_TURN=1 additionally fires the
# single gated, billable read-only chat turn and correlates it by trace_id.
.PHONY: observability-livecheck
observability-livecheck: ## Observability live-check (SPEC-065 R-4): mocked proof by default; LIVE=1 read-only cluster pre-flight; LIVE=1 DRIVE_TURN=1 the gated billable one-turn correlation
	@LUBAN_OBS_DRIVE_PAID_TURN="$(DRIVE_TURN)" sh $(E2E_DIR)/observability-livecheck.sh $(if $(LIVE),--live,--local)

# SPEC-076 R-8: the bounded-diagnosis live-check proves the read-only
# orchestration loop runs bounded and read-only end to end (the four-point gate's
# point 3). The default (--local) runs the mocked-I/O pytest proof of the
# pipeline logic — no cluster, no network, no paid call — which is also collected
# by `make test`. LIVE=1 runs the read-only two-tier route pre-flight; LIVE=1
# DRIVE_TURN=1 additionally drives one gated, billable bounded read-only diagnosis
# per wired runbook (k8s-pod-degradation + observability-alert live,
# servicenow-incident against the SPEC-067 mock) and asserts no mutation dispatch.
.PHONY: diagnosis-livecheck
diagnosis-livecheck: ## Bounded-diagnosis live-check (SPEC-076 R-8): mocked proof by default; LIVE=1 read-only cluster pre-flight; LIVE=1 DRIVE_TURN=1 the gated billable bounded read-only fan-out
	@LUBAN_DIAGNOSIS_DRIVE_PAID_TURN="$(DRIVE_TURN)" sh $(E2E_DIR)/diagnosis-livecheck.sh $(if $(LIVE),--live,--local)

# SPEC-077 R-8: the remediation-staging live-check proves the operator-initiated
# diagnose→act trigger PARKS a proposed remediation end to end and never
# dispatches it (the four-point gate's point 3, the mutation ceiling). The default
# (--local) runs the mocked-I/O pytest proof of the pipeline logic — no cluster,
# no network, no paid call — which is also collected by `make test`. LIVE=1 runs
# the read-only two-tier route pre-flight; LIVE=1 DRIVE_TURN=1 additionally drives
# ONE gated, billable staging turn for a stageable profile (k8s-pod-degradation)
# and asserts the proposal parks with ZERO execution_requested, plus the
# non-billable R-3 deny-by-default 403 and R-2 fail-closed 4xx guards.
.PHONY: remediation-livecheck
remediation-livecheck: ## Remediation-staging live-check (SPEC-077 R-8): mocked proof by default; LIVE=1 read-only cluster pre-flight; LIVE=1 DRIVE_TURN=1 the gated billable one-turn park + zero-dispatch proof
	@LUBAN_REMEDIATION_DRIVE_PAID_TURN="$(DRIVE_TURN)" sh $(E2E_DIR)/remediation-livecheck.sh $(if $(LIVE),--live,--local)

# SPEC-078 R-7 (OQ-6): the conversational-remediation live-check proves the
# human-requested, remediation-intent CHAT turn drives diagnose → propose → stage
# in-process, PARKS one proposal end to end and never dispatches it (the four-point
# gate's point 3, the mutation ceiling) — the same ceiling SPEC-077 proves, through
# the conversational composition. The default (--local) runs the mocked-I/O pytest
# proof of the pipeline logic — no cluster, no network, no paid call — which is also
# collected by `make test`. LIVE=1 runs the read-only two-tier chat-route
# pre-flight; LIVE=1 DRIVE_TURN=1 additionally drives ONE gated, billable
# conversational remediation turn for a stageable profile (k8s-pod-degradation) and
# asserts the proposal parks with ZERO execution_requested, plus the non-billable
# R-3/R-5 remediate:stage widening-gate 403 and the R-2 fail-closed 4xx guard.
.PHONY: conversational-remediation-livecheck
conversational-remediation-livecheck: ## Conversational-remediation live-check (SPEC-078 R-7): mocked proof by default; LIVE=1 read-only cluster pre-flight; LIVE=1 DRIVE_TURN=1 the gated billable one-turn park + zero-dispatch proof
	@LUBAN_CONVERSATIONAL_REMEDIATION_DRIVE_PAID_TURN="$(DRIVE_TURN)" sh $(E2E_DIR)/conversational-remediation-livecheck.sh $(if $(LIVE),--live,--local)

# SPEC-080 R-8: the agent-initiated-clarification live-check proves a read-only
# AskUser park → owner answer → SAME-turn resume runs end to end and never
# mutates, dispatches, or auto-approves (the four-point gate's point 3 — a
# clarification is strictly *less* than the confirmation path). The default
# (--local) runs the mocked-I/O pytest proof of the pipeline logic — no cluster,
# no network, no paid call — which is also collected by `make test`. LIVE=1 runs
# the read-only two-tier chat-route + answer-route pre-flight; LIVE=1 DRIVE_TURN=1
# additionally (with AGENT_ASKUSER_ENABLED committed on) drives ONE gated,
# billable clarification turn and asserts it parks on clarification_request, the
# owner answers in-line, the same turn resumes to message_end audited as
# chat_completed (the closed enum), and ZERO execution_requested /
# confirmation_decided surface across the session family.
.PHONY: clarification-livecheck
clarification-livecheck: ## Agent-initiated-clarification live-check (SPEC-080 R-8): mocked proof by default; LIVE=1 read-only cluster pre-flight; LIVE=1 DRIVE_TURN=1 the gated billable park → owner-answer → same-turn resume + zero-mutation proof
	@LUBAN_CLARIFICATION_DRIVE_PAID_TURN="$(DRIVE_TURN)" sh $(E2E_DIR)/clarification-livecheck.sh $(if $(LIVE),--live,--local)

.PHONY: secret-delivery-demo
secret-delivery-demo: ## Run the local sample handoff proof (uv + installed portal npm dependencies; no cluster)
	@sh $(SAMPLES_DIR)/acme-admin/password-reset/demo/demo.sh --secret-delivery-local

.PHONY: audit-contract-test
audit-contract-test: ## Prove audit delegation filtering and legacy migration with disposable Postgres
	@uv run --frozen --project products/audit-service python products/audit-service/tests/integration/audit_contract.py

.PHONY: delegated-custody-test
delegated-custody-test: ## Prove delegated custody and publication fencing with disposable Postgres
	@uv run --frozen --project products/tool-gateway python products/tool-gateway/tests/integration/delegated_custody.py

.PHONY: delegated-runtime-test
delegated-runtime-test: ## Prove the real delegated runtime (routes + HTTP/MCP adapters + cross-user approval matrix) against fixture OAuth/TLS and disposable Postgres
	@uv run --frozen --project products/tool-gateway python products/tool-gateway/tests/integration/delegated_runtime.py

.PHONY: delegated-multiproc-test
delegated-multiproc-test: ## Prove independently started gateway processes against shared custody (cross-replica callback/refresh, restart, revocation, configuration removal)
	@uv run --frozen --project products/tool-gateway python products/tool-gateway/tests/integration/delegated_multiproc.py

.PHONY: delegated-edge-test
delegated-edge-test: ## Prove the real platform-gateway browser edge over generated TLS (cookie-bound navigation, authorized return, different-browser/expiry fail-closed, canceled/failed states, secret-safe edge logs)
	@uv run --frozen --project products/tool-gateway python products/tool-gateway/tests/integration/delegated_edge.py

.PHONY: execution-failure-test
execution-failure-test: ## Prove crash safety with disposable Postgres and independent processes
	@sh $(E2E_DIR)/execution-failure-test.sh

.PHONY: execution-acceptance
execution-acceptance: ## Run separately authorized isolated acme-admin acceptance (no live defaults)
	@python3 $(SAMPLES_DIR)/acme-admin/execution_acceptance.py $(ACCEPTANCE_ARGS)

# SPEC-063 R-8c: the operator-portal SPA is not a uv product, so `make test`
# never covers it. The delivery gate runs its full Vitest suite (which fails on
# zero tests, so there is no skip/zero-tests green path) and its typechecked
# production build. No integration skip toggle is accepted as a release pass.
.PHONY: portal-test
portal-test: ## Run the operator-portal SPA unit suite and production build (vitest + tsc/vite)
	@$(MAKE) -C products/operator-portal test || exit 1
	@$(MAKE) -C products/operator-portal web-build || exit 1

.PHONY: verify
verify: test overlays validate-dashboards docs-check validate-policy validate-policy-scenarios validate-version validate-secret-vocabulary validate-password-policy secret-delivery-demo portal-test audit-contract-test delegated-custody-test delegated-runtime-test delegated-multiproc-test delegated-edge-test execution-failure-test ## Verification gate: product, contract, policy, overlay, dashboard, docs, portal, secret-delivery, delegated custody/runtime/multi-process/edge, and execution failure proofs

.PHONY: deploy
deploy: ## Deploy the dev-k8s overlay to the current cluster (wraps deploy.sh)
	@$(GITOPS_DIR)/dev-k8s/deploy.sh

.PHONY: deploy-samples
deploy-samples: ## Install tutorial sample skills into the dev cluster (SAMPLE=<path> selects one; default all)
	@SAMPLE="$(SAMPLE)" $(SAMPLES_DIR)/deploy-samples.sh $(NAMESPACE)

.PHONY: undeploy-samples
undeploy-samples: ## Remove all tutorial sample skills from the dev cluster
	@ACTION=undeploy $(SAMPLES_DIR)/deploy-samples.sh $(NAMESPACE)

# The acme-admin sample application (SPEC-059 R-6). Out-of-band for the same
# reason the skills are: SPEC-050 R-11 keeps samples out of the base overlay,
# so `make deploy` never names one. The script builds with the coordinated
# IMAGE_TAG, applies samples/acme-admin/deploy/, and then asserts the app is
# reachable and honest before it exits 0.
.PHONY: deploy-sample-app deploy_sample_app undeploy-sample-app
deploy-sample-app: ## Build and deploy the acme-admin sample app to the dev cluster
	@$(SAMPLES_DIR)/acme-admin/deploy.sh $(NAMESPACE)

deploy_sample_app: deploy-sample-app ## Alias for deploy-sample-app (underscore spelling)

undeploy-sample-app: ## Remove the acme-admin sample app from the dev cluster
	@ACTION=undeploy $(SAMPLES_DIR)/acme-admin/deploy.sh $(NAMESPACE)

.PHONY: e2e
e2e: ## Run the e2e demo scripts against the deployed dev cluster
	@echo "Prerequisites: 'make deploy' completed, plus port-forwards for the chat legs:"
	@echo "  kubectl -n dev-luban-aiops port-forward svc/platform-gateway 18083:8000"
	@echo "  kubectl -n dev-luban-aiops port-forward svc/identity-service 18081:8000"
	@echo "The acme-admin suite additionally needs 'make deploy-sample-app' and"
	@echo "'make deploy-samples' to have been run; it fails loudly naming them if not."
	@status=0; \
	for script in $(E2E_DIR)/skills-demo.sh $(E2E_DIR)/incident-demo.sh $(E2E_DIR)/mutating-demo.sh $(E2E_DIR)/http-check-demo.sh $(E2E_DIR)/ansible-mcp-check.sh $(E2E_DIR)/servicenow-check.sh $(E2E_DIR)/secret-delivery-demo.sh $(E2E_DIR)/observability-livecheck.sh $(E2E_DIR)/diagnosis-livecheck.sh $(E2E_DIR)/remediation-livecheck.sh $(E2E_DIR)/conversational-remediation-livecheck.sh $(E2E_DIR)/clarification-livecheck.sh $(SAMPLES_DIR)/acme-admin/demo-suite.sh; do \
		echo "==> $$script"; \
		sh $$script || status=1; \
	done; \
	if [ $$status -ne 0 ]; then echo "E2E: one or more demos failed"; exit 1; fi; \
	echo "E2E_OK: all demos passed"

.PHONY: clean
clean: ## Remove Python caches and image build state
	@find . -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
	@find . -type d -name .pytest_cache -prune -exec rm -rf {} + 2>/dev/null || true
	@rm -f $(IMAGE_STATE)
