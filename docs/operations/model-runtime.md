# Model runtime operations

This runbook covers Recursion's LiteLLM-backed research workflow: the
planner and specialist calls made through the model gateway, including
the optional draft campaign proposal workflow.

## Scope and safety boundary

- LiteLLM is a provider-call adapter only. Recursion's `ModelGateway`
  remains the authority for route eligibility, spend policy, quota
  admission, replay protection, and pricing.
- Recursion's versioned rate card remains the accounting authority.
  A cost reported by LiteLLM or a provider is evidence; it does not
  replace rate-card pricing or campaign settlement.
- There is no LiteLLM Router, automatic fallback, or hidden retry in
  this deployment. A failed live call never falls back to the fake
  model.
- Supply provider keys through the environment of the process that dispatches model
  calls. Keep the runtime config, frontend, evaluator, execution worker, logs,
  tickets and runbook free of those credentials.
- The deterministic `research-smoke` path remains offline and key-free.

The default campaign deployment executes frozen retrieval candidates with
its existing ranker and evaluator. The optional setup below enables model
proposals in draft campaigns. `research-live` exercises the standalone graph.

## 1. Create a model runtime config

Start from the checked-in example:

```bash
cp config/model-runtime.example.json .local/model-runtime.json
```

Keep the real local config in an ignored/private location such as
`.local/`. The example is deliberately non-operational: its
placeholders and expired evidence must fail closed.

Edit the copy, not the example. A usable config must define, without
any secret values:

1. `spend_mode` — normally `free_only` for an approved verified-free
   route. Do not label a metered route as free-only.
2. One route per provider/model/feature combination, including:
   - a unique `route_id`;
   - an operator provider-account alias (never a provider account ID
     or key);
   - the exact LiteLLM model string;
   - `feature`: `plan` or `specialist`;
   - `charge_class`: `verified_zero` or `metered`;
   - the rate-card version;
   - capability and data-policy evidence references;
   - timezone-aware `verified_at` and `expires_at` values.
3. The plan route ID and the specialist route for every logical model
   ID used by the research graph.
4. `model_profiles`, mapping the `research` and `reasoning` agent
   profiles to logical model IDs that have specialist routes.
5. A matching rate card for every route. Rates are decimal strings in
   the config, not JSON floating-point numbers. A `verified_zero`
   route must have exactly zero rates and evidence supporting the
   free claim.
6. Request and token quota windows for every route's provider alias.
   The windows must cover the time of the run. An unknown or missing
   limit denies admission; it is not treated as unlimited.
7. For each route's adapter, the **name** of the key environment
   variable, for example `api_key_env: "OPENAI_API_KEY"`. Never put
   the key itself in the JSON file.

Structured-output support is model-specific. During the Phase 0
spike, LiteLLM reported schema support for
`openai/gpt-4o-mini` and `gemini/gemini-2.5-flash`, but not for
`groq/llama-3.3-70b-versatile` or
`openrouter/openai/gpt-4o-mini`. Treat that as spike evidence, not a
permanent guarantee: run `model-check` and the live proof for the
exact route before relying on it.

Choose the adapter's `structured_output` setting for each approved
route. `schema` uses native schema support and is the default.
`json` sends JSON-object mode and includes the schema in the prompt.
`prompt` includes the schema in the prompt and uses ordinary text
completion. All three validate the same research contracts locally.
Set `temperature` to `null` for models that require their default.
Each route's capability evidence should cover its chosen mode.

## 2. Evidence requirements

A route needs current evidence for all of the following:

- **Capability:** the provider/model can perform the required call and
  structured output for the route's feature.
- **Data policy:** the provider terms and account settings are
  approved for the data Recursion will send.
- **Pricing/free status:** a metered route has an approved rate card;
  a verified-zero route has evidence that the specific account,
  model, and usage are free for the validity interval.
- **Quota:** the provider/account limits used in the quota windows
  are known and recorded by the operator.

Evidence references should point to the operator's retained source:
a dated provider page, account record, internal approval, or other
auditable reference. A zero price in LiteLLM's model catalogue is not,
by itself, proof that a route is free for this account.

When evidence expires, the route must stop being used. Renew the
evidence and validity interval first; do not extend dates without
rechecking the underlying claim.

## 3. Set provider keys without committing secrets

Put the exact LiteLLM model strings in the project's private `.env`.
The available roles are:

```bash
RECURSION_PLANNER_MODEL=provider/approved-plan-model
RECURSION_RESEARCH_MODEL=another-provider/approved-research-model
RECURSION_REASONING_MODEL=provider/approved-reasoning-model
```

Each value selects a route of the corresponding feature from the
runtime config. Add `RECURSION_PLANNER_PROVIDER`,
`RECURSION_RESEARCH_PROVIDER` or `RECURSION_REASONING_PROVIDER` with the
configured account alias if multiple routes match the same model.
An unset selector uses the runtime config's default for that role.
Specialist routes selected together need distinct logical model IDs
when they represent different routes.

Name the environment variables each route needs in `api_key_env` and
`api_base_env`. For key-and-endpoint based models, use a provider
variable such as `OPENAI_API_KEY` or the generic per-role variables
documented in `.env.example`. SDK authentication for providers using
cloud identity, files or additional settings must be available to the
research process.

Rules:

- Do not paste a real key into the runtime config, `.env.example`,
  source control, shell history shared with others, logs, or chat.
- A local `.env` file must stay private and uncommitted.
- In a managed environment, inject the key from the secret manager
  into only the model-calling process.
- Verify presence by variable name only. Never print the value to
  prove that it is set.
- Compose forwards the selectors, role-based keys and endpoints, and
  common provider variables only to `research-live`. Set
  `RECURSION_MODEL_PROVIDER_ENV_FILE` to a private provider-only env
  file for additional SDK variables. Variables explicitly mapped by
  Compose are taken from the project `.env` or shell.

## 4. Validate with `model-check`

Run the offline check before any live call. From the repository root
in an environment installed with the `agents` and `models` extras:

```bash
uv run --locked --extra agents --extra models --env-file .env research model-check \
  --config .local/model-runtime.json
```

`model-check` must make no provider call. It validates, as applicable:

- the config schema and strict fields;
- exact environment model selection and current rate-card applicability;
- route evidence validity at the current time;
- quota-window coverage;
- specialist routes for the configured model profiles;
- presence of each named key and API-base variable, by name only;
- SDK importability and native schema capability for `schema` routes.

The command uses the bundled SDK model catalogue. It cannot verify
remote credentials, provider quota or model behavior. Those require a
separate bounded live check.

Do not proceed to a live run if `model-check` fails. Fix the config,
evidence, quota, or secret injection and run it again.

For the Compose service, the same check can be run against the
mounted config by overriding the service command:

```bash
RECURSION_MODEL_RUNTIME_CONFIG=/absolute/path/to/model-runtime.json \
docker compose --profile tools run --rm research-live \
  model-check --config /app/config/model-runtime.json
```

## 5. Run `research-live` on the public fixture

The first live proof uses the bundled public fixture. It does not use
campaign data or holdout labels.

Local run:

```bash
uv run --locked --extra agents --extra models --env-file .env research research-live \
  --config .local/model-runtime.json
```

Compose run:

```bash
docker compose --profile tools run --rm --build research-live
```

Set `RECURSION_MODEL_RUNTIME_CONFIG` in the project `.env` to the
private runtime config's path. Compose mounts it read-only at
`/app/config/model-runtime.json`. The research service publishes no
ports and uses the `egress` network.

A successful run should produce validated planner and specialist
results. Any configuration, policy, quota, provider, or structured
output failure must exit as an error. It must not substitute the
deterministic smoke result.

## 6. Read the output

The exact JSON envelope is owned by the CLI, but the operator-relevant
fields are:

### Gateway operation entries

- `route_id` — the approved Recursion route used for the call.
- `cost_micros` — the Recursion rate-card cost in integer USD micros.
  Divide by `1,000,000` to express it in dollars.
- `rate_card_version` — the versioned card used for pricing.
- `attempt_no` — the gateway operation attempt number. A settled
  replay returns the stored result and must not create another
  provider call.

### Usage records

- `kind` — `plan` or `specialist`.
- `model_id` — Recursion's logical model ID.
- `route_id` — the route that carried the call.
- `provider_request_id` — the provider/LiteLLM response ID, when the
  provider supplies one. Use this for dashboard reconciliation.
- `reported_model` — the model identifier returned by the provider,
  when supplied. It must match the configured model or an explicitly
  accepted alias.
- `prompt_tokens` and `completion_tokens` — token counts for the call.
- `source` — `provider` when the provider reported token usage, or
  `estimate` when Recursion had to estimate it.
- `provider_charge_micros` — the provider-reported charge converted
  to integer micros, when a charge was reported. `null` means no
  charge was reported; it does not prove the charge was zero.
- `litellm_cost_micros` is the SDK's response-cost evidence. LiteLLM can
  compute it from its catalogue and token usage. Confirm spend through
  the provider account.

If token usage is estimated or provider cost is absent, record that
fact in the run evidence. Do not rewrite an estimate as a measured
provider value.

## 7. Reconcile with the provider

For the first live run on a route, and after any pricing or provider
change:

1. Find the provider dashboard/API record using
   `provider_request_id`, time, account/project, and model.
2. Compare the provider's model with `reported_model` and the
   configured route model.
3. Compare provider token counts with the usage record. Investigate
   material differences before relying on the route.
4. Compare the provider-reported charge with
   `provider_charge_micros`.
5. Independently recompute the expected Recursion cost from the
   usage record and the named `rate_card_version`; compare it with
   `cost_micros`.
6. For a verified-zero route, confirm both the rate-card result and
   the provider record show no charge.
7. Record the route ID, rate-card version, provider request ID,
   token source, and reconciliation result in the run evidence.

If the provider and Recursion disagree, preserve both records and
stop using the route for further proof runs until the difference is
explained. Do not edit a usage record to force a match.

## 8. Incident and failure handling

### Quota exhaustion

Symptoms: a typed quota error, often with `next_eligible_at`.

- Admission denied by quota means that call was not dispatched.
- Do not retry in a loop and do not raise limits just to make a test
  pass.
- Wait until the next eligible time, or have an operator correct the
  quota windows from verified provider limits.
- Check whether a provider 429 also created a cooldown. A provider
  rate limit is separate from Recursion's configured window.
- Record the provider alias, dimension (`requests` or `tokens`), and
  next eligible time.

### Route evidence expiry

Symptoms: route registration or `model-check` reports expired or
not-yet-valid evidence, or the gateway raises a route-ineligible
error.

- No provider call should be made on an ineligible route.
- Recheck capability, data policy, pricing/free status, and quota
  evidence with the provider/account owner.
- Update the evidence references and validity interval in the local
  runtime config.
- Run `model-check` again before a live call.

### Unexpected charge on a verified-zero route

Symptoms: `provider_charge_micros` is greater than zero for a
`verified_zero` route, or an unexpected-charge error is raised.

- Treat the charge as real spend. Do not delete or rewrite the usage
  record.
- Stop further calls on the route. The gateway suspends a route when
  it detects a charge that contradicts the verified-zero claim. The
  standalone process stores the suspension in memory. Withdraw the
  route from the config before launching a new process.
- Reconcile the charge in the provider account.
- Recheck whether the account, model, feature, or usage was actually
  eligible for free use.
- Keep the route withdrawn until the evidence and rate card are
  corrected and the owner approves its return.

### Uncertain operation

Symptoms: timeout, connection failure after dispatch, reported-model
mismatch, or an `OperationUncertainError` when the same operation is
replayed.

- Do not resend the same operation blindly. The provider may already
  have received and billed the request.
- Reconcile first using the provider request ID if available, or the
  time window, account, route model, and token/cost records.
- The current gateway operation store is process-local. After a
  process restart, do not claim durable replay protection for an
  operation that was in flight in the old process.
- If reconciliation cannot establish the outcome, record it as
  uncertain and obtain an operator decision before creating a new
  operation.

### Invalid structured output

Symptoms: the provider returns empty content, a refusal, a tool call
instead of text, invalid JSON, or JSON that fails the `ResearchPlan`
or `SpecialistFinding` schema.

- The result is rejected. Do not repair it manually into a plausible
  finding and do not fall back to the fake model.
- Usage from the provider response is still recorded because the call
  may be billable.
- Check that the exact model supports the structured-output mode used
  by the adapter.
- Preserve the error type and provider request ID for diagnosis, but
  do not log secrets or unnecessary prompt data.

### Reported model mismatch

Symptoms: `reported_model` is neither the configured model nor an
explicitly accepted alias.

- Treat the dispatch outcome as uncertain for policy purposes, even
  if a syntactically valid response was returned.
- Check for provider-side routing, aggregator behaviour, or a dated
  model alias that was not approved in the route config.
- Add an alias only when the operator has verified that it is the
  same approved model/deployment. Otherwise withdraw the route.

### Provider or LiteLLM error

- Authentication and model-not-found errors are configuration
  failures: check the key variable name, provider account, and exact
  model string.
- Bad-request, context-window, content-policy, and unsupported
  parameter errors are not retried automatically.
- A missing key must fail before dispatch. Confirm that the variable
  is present in the model-calling process, not merely in another
  shell or service.

## 9. Key rotation

1. Create the replacement key in the provider account.
2. Update the secret in the local environment or secret manager.
3. Restart only the model-calling process or `research-live` service
   so it receives the new value.
4. Run `model-check`.
5. Run one small approved live proof and reconcile its request ID.
6. Revoke the old key at the provider.
7. Confirm the old key is absent from the runtime config and all
   committed files; it should never have been present there.

If a key may have been exposed, revoke it immediately, rotate it, and
withdraw the affected route until the replacement is in place.

## 10. Suspend or withdraw a route

For an immediate stop:

1. Remove the route from the active local runtime config, or replace
   its evidence validity with an already-expired interval in a new
   local config revision. Keep the prior config revision for audit.
2. Restart the model-calling process so it loads the revised config.
3. Run `model-check` and confirm the route is no longer admitted.
4. If the process has an in-memory gateway suspension for the route,
   do not rely on it across restarts; the config withdrawal is the
   durable operator action at this phase.
5. Record why the route was withdrawn: expiry, unexpected charge,
   model mismatch, provider incident, key rotation, or owner
   decision.

Do not add another route as an automatic fallback while withdrawing a
route. A replacement route requires its own evidence, rate card,
quota windows, `model-check`, and live reconciliation.

## 11. Operator checklist for a first route

- [ ] Provider and exact model approved by the owner.
- [ ] Capability, data-policy, pricing/free, and quota evidence
      recorded and current.
- [ ] Runtime config created outside the committed example and
      contains no secret values.
- [ ] Rate card matches every route's provider, model, feature, and
      charge class.
- [ ] Request and token quota windows cover the planned run.
- [ ] Only the required provider key is injected into the
      model-calling process.
- [ ] `model-check` passes without a provider call.
- [ ] One `research-live` run on the public fixture succeeds.
- [ ] Provider request, tokens, model, and cost are reconciled.
- [ ] The team understands that campaigns are not LiteLLM-enabled
      until the later campaign phase.
## Campaign candidate proposals

### Hosted knowledge embeddings

The Compose knowledge overlay and the retrieval study require explicit
`RECURSION_ENABLE_HOSTED_EMBEDDINGS=1` before using a hosted adapter. Set one
approved workspace and project, a provider account alias shared with chat
when the provider shares quota, a route ID, pricing version, UTC expiry,
data-policy and eligibility evidence references, and the expected response
model. The application checks these values against the DB rate catalog and
requires zero price and zero monetary budget.

Register the embedding route with feature `embedding`. The rate-card
`billable_units` must include `embedding_workspace` and `embedding_project`
for the approved scope and `embedding_profile`, the Recursion canonical
JSON SHA-256 of `[model, api_base_or_null, expected_response_model, 1536, "raw-vector-v1"]`.
Register request and token windows for its provider account alias. Project
embedding admission and shared account receipts commit before dispatch.
Unexpected positive cost evidence suspends the route and preserves the pending
receipt until an operator reconciles it. Keep this route disabled until
separately authorized provider validation.

Durable draft research requires an immutable operator-registered USD row in
`ar.model_rate_cards` for the exact provider account alias, model, feature and
pricing version. Register the row through the trusted migration operator.
Use approved evidence, explicit zero rates, the configured data-policy
reference, and the route's capability evidence reference as
`eligibility_evidence_ref`. Leave extras empty for a verified-zero route.
The research worker requires one active window per configured request and
token dimension. It records its dispatch marker and both receipts in the
same transaction as the campaign's zero-cost reservation.

If a worker exits after dispatch authorization and before receipt settlement,
reconcile the uncertain reservation with provider evidence before proceeding.
For a durable operation, supply both `--confirmed-tokens` and
`--confirmed-cost-micros` to the existing scoped `--reconcile-research`
command. A positive confirmed charge suspends the route for that provider
account. Existing aggregate-window reservations from older releases must be
reviewed by the operator; the new code leaves their counters intact.

The draft campaign's Limits step can request a candidate from the configured research specialist after a saved protocol's baseline preview finds a development miss. The request sends the campaign objective, baseline configuration, sampled development query text and document IDs. Confirm that the route's data-handling policy covers this evidence before using it with a sensitive project.

For Compose, set `RECURSION_MODEL_RUNTIME_CONFIG` to the approved JSON file and configure the existing provider-only environment file with the credential variables referenced by that config. Use the same Compose override each time you manage this API instance.

```sh
docker compose -f compose.yaml -f compose.model-proposals.yaml up -d --build api
```

For a host-run API with the `api`, `agents` and `models` extras installed, point `RECURSION_API_MODEL_RUNTIME_CONFIG` at the approved file and start the normal API worker with the provider variables set.

One proposal is dispatched per campaign revision, protocol and baseline configuration in the running API process. The gateway checks provider quota and reserves estimated campaign spend before dispatch. The draft's budget reflects actual usage when it is available. The candidate remains a draft suggestion until the user adds it to the candidate list and confirms freeze. The optional development comparison uses the same local BM25 operator as the preview and has no provider spend.

