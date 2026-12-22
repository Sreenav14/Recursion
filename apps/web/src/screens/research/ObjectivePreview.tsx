import { useEffect, useState } from "react";
import { LoaderCircle, Sparkles } from "lucide-react";
import { useMutation } from "@tanstack/react-query";
import { OBJECTIVE_PREVIEW_TIMEOUT_MS } from "../../api/client";
import { useSession } from "../../api/session";
import { Button } from "../../components/ui/Button";
import { Dialog } from "../../components/ui/Dialog";
import { Field, Textarea } from "../../components/ui/Input";
import { Notice, ProblemNotice } from "../../components/ui/Notice";
import { useIdempotentAction } from "../../lib/idempotency";
import { ApiError } from "../../lib/problem";
import type { ObjectiveClarificationAnswer, ObjectiveInterpretation, ObjectiveInterpretationInput } from "../../lib/research";
import type { ProjectScope } from "../../lib/types";

function PreviewProgress() {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const start = performance.now();
    const timer = window.setInterval(() => setSeconds(Math.floor((performance.now() - start) / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return <div className="grid gap-1 rounded-lg border border-line p-3">
    <div className="flex items-center gap-2">
      <LoaderCircle aria-hidden size={18} className="motion-safe:animate-spin" />
      <strong role="status">Waiting for the planner</strong>
      <span className="ml-auto text-sm tabular-nums">{seconds}s elapsed</span>
    </div>
    <p className="text-sm text-muted">Keep this page open. The preview waits up to {OBJECTIVE_PREVIEW_TIMEOUT_MS / 1000} seconds.
      Research hasn’t started. No automatic retries.</p>
  </div>;
}

export function ResourceNeeds({ needs }: Pick<ObjectiveInterpretation, "needs">) {
  if (needs == null) return null;
  return <section aria-label="Resource needs" className="grid gap-2 border-t border-line pt-3">
    <h3 className="font-semibold">What this research needs</h3>
    {needs.length === 0 ? <p className="text-sm text-muted">No additional resources identified.</p> : <>
      <ul className="grid gap-3">
        {needs.map(need => <li key={need.resource} className="grid gap-1 break-words">
          <div className="flex flex-wrap items-baseline gap-x-2">
            {need.kind && <span className="rounded-md bg-raised px-2 py-1 text-xs font-medium capitalize">
              {need.kind.replace(/_/g, " ")}
            </span>}
            <strong>{need.resource}</strong>
            <span className="text-xs text-muted">{need.required ? "Required for a supported answer" : "Optional"}</span>
          </div>
          <p className="text-sm">{need.purpose}</p>
        </li>)}
      </ul>
      <p className="text-sm text-muted">These are proposed inputs. Saving the plan grants no access or permission to spend.</p>
    </>}
  </section>;
}

export function ObjectivePreview({ scope, input, available, checking, metered, maxOutputTokens, acceptsTokenCap, answerLimit = 600, disabled, onReviewed, onUnavailable }: {
  scope: ProjectScope;
  input: ObjectiveInterpretationInput;
  available: boolean;
  checking: boolean;
  answerLimit?: number;
  metered: boolean;
  maxOutputTokens?: number | null;
  acceptsTokenCap?: boolean;
  disabled: boolean;
  onUnavailable?: (key: string) => void;
  onReviewed: (key: string, value: ObjectiveInterpretation, answers: ObjectiveClarificationAnswer[]) => void;
}) {
  const { client } = useSession();
  const idempotency = useIdempotentAction();
  const draftKey = JSON.stringify(input);
  const [last, setLast] = useState<{ key: string; value: ObjectiveInterpretation; answers: ObjectiveClarificationAnswer[] }>();
  const [attempt, setAttempt] = useState(0);
  const [answers, setAnswers] = useState(() => new Map<string, string>());
  const [paidRequest, setPaidRequest] = useState<ObjectiveInterpretationInput>();
  type Sent = { key: string; body: ObjectiveInterpretationInput; paid?: true; cap?: number; replayKey?: string; newAuthorization?: string };
  const [uncertain, setUncertain] = useState<Sent>();
  const pendingReceipt = uncertain?.key === draftKey ? uncertain : undefined;
  const preview = last?.key === draftKey ? last.value : undefined;
  const priorAnswers = last?.key === draftKey ? last.answers : [];
  const mutation = useMutation({
    mutationKey: ["objective-preview", scope.workspaceId, scope.projectId],
    networkMode: "always",
    retry: false,
    mutationFn: ({ key: draft, body, paid, cap, replayKey, newAuthorization }: Sent) => replayKey
      ? client.interpretObjective(scope, body, replayKey, paid, cap, true)
      : idempotency.run(
      `objective-interpretation:${scope.workspaceId}:${scope.projectId}:${newAuthorization ?? attempt}:${paid ? "metered" : "preview"}:${cap ?? "default"}:${JSON.stringify(body)}`,
      async key => {
        try {
          return await (paid && cap != null ? client.interpretObjective(scope, body, key, true, cap)
            : paid ? client.interpretObjective(scope, body, key, true) : client.interpretObjective(scope, body, key));
        } catch (error) {
          if (paid && (!(error instanceof ApiError) || error.status === 0 || (error.status >= 500 && !["OBJECTIVE_PREVIEW_OUTPUT_TRUNCATED", "OBJECTIVE_PREVIEW_PROJECT_BUSY"].includes(error.code)) ||
            ["NETWORK_ERROR", "OBJECTIVE_PREVIEW_TIMEOUT", "OBJECTIVE_PREVIEW_ALREADY_DISPATCHED", "OBJECTIVE_PREVIEW_OUTCOME_UNKNOWN"].includes(error.code))) {
            setUncertain({ key: draft, body, paid, cap, replayKey: key });
          }
          throw error;
        }
      },
    ),
    onError: (error, { key }) => {
      if (error instanceof ApiError && error.status >= 400) {
        setAttempt(current => current + 1);
      }
      onUnavailable?.(key);
    },
    onSuccess: (value, { key, body }) => {
      setUncertain(undefined);
      setLast({ key, value, answers: body.clarification_answers ?? [] });
      onReviewed(key, value, body.clarification_answers ?? []);
      setAnswers(new Map());
    },
  });
  useEffect(() => {
    if (!preview) return;
    const target = document.getElementById(preview.clarifying_questions.length ? "objective-questions" : "objective-preview");
    target?.focus({ preventScroll: true });
    target?.scrollIntoView?.({ block: "start" });
  }, [preview]);
  const truncated = mutation.variables?.key === draftKey && mutation.error instanceof ApiError &&
    mutation.error.code === "OBJECTIVE_PREVIEW_OUTPUT_TRUNCATED" ? mutation.error.problem : null;
  const protectPreview = mutation.isPending || Boolean(preview) || Boolean(mutation.error);
  useEffect(() => {
    if (!protectPreview) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [protectPreview]);
  const questions = preview?.clarifying_questions ?? [];
  const [limit, setLimit] = useState<string>();
  const adjustable = metered && acceptsTokenCap && maxOutputTokens != null;
  const cap = adjustable ? Number(limit ?? Math.min(8192, maxOutputTokens)) : maxOutputTokens;
  const validCap = !adjustable || (Number.isSafeInteger(cap) && cap! > 0 && cap! <= maxOutputTokens);
  const allowanceText = !validCap ? "Choose a whole number within the allowed range." : cap != null
    ? `The response is capped at ${cap.toLocaleString("en-US")} output tokens.`
    : "No preview output token cap is set.";
  const canSend = available && !!input.objective && !disabled && !mutation.isPending;
  const overAnswerLimit = priorAnswers.length + questions.length > 6;
  const requestInterpretation = (body: ObjectiveInterpretationInput) => {
    if (!canSend) return;
    if (metered) setPaidRequest(body);
    else mutation.mutate({ key: draftKey, body });
  };
  const answerLength = (question: string) => Array.from(answers.get(question)?.trim() ?? "").length;
  const invalidAnswer = questions.some(({ question }) => !answerLength(question) || answerLength(question) > answerLimit);
  const update = () => {
    const submitted = questions.map(({ question }) => ({ question, answer: answers.get(question)?.trim() ?? "" }));
    if (!canSend || overAnswerLimit || !submitted.length || invalidAnswer) return;
    requestInterpretation({ ...input, clarification_answers: [...priorAnswers, ...submitted] });
  };

  return <div id="objective-preview" tabIndex={-1} className="research-preview grid min-w-0 scroll-mt-24 gap-2" aria-busy={mutation.isPending}>
    {mutation.isPending && <PreviewProgress />}
    {!mutation.isPending && <>
    {pendingReceipt && <Notice tone="warning">
      <p>The previous request may already have been billed. Check for its saved result without starting another model call.</p>
      <Button type="button" onClick={() => mutation.mutate(pendingReceipt)} disabled={disabled}>Check previous result</Button>
      <Button type="button" onClick={() => setPaidRequest(pendingReceipt.body)} disabled={!canSend}>Request a new paid interpretation</Button>
    </Notice>}
    {!preview && !pendingReceipt && <Button type="button" variant={available ? "primary" : "default"} className="w-fit" disabled={!canSend}
      onClick={() => requestInterpretation(input)}><Sparkles size={16} aria-hidden />{truncated ? "Retry interpretation" : "Interpret objective"}</Button>}
    {!preview && !pendingReceipt && !truncated && <p className="text-sm text-muted">{available
      ? metered ? "The configured planner is metered. You can approve one interpretation before sending the objective."
        : "Sends this draft, your answers, supplied references, and scoped attachment metadata to the no-cost planner. It does not send attachment contents or start research."
      : checking ? "Checking planner availability."
        : metered ? "Metered interpretation is unavailable here. A workspace owner can authorize it for an eligible project."
          : "A verified no-cost planner is not available for preview. You can save the objective as pending."}</p>}
    </>}
    <Dialog open={Boolean(paidRequest)} title="Authorize one metered interpretation" onClose={() => setPaidRequest(undefined)}
      footer={paidRequest && <>
        <Button onClick={() => setPaidRequest(undefined)}>Cancel</Button>
        <Button variant="primary" disabled={!canSend || !validCap} onClick={() => {
          if (!paidRequest || !canSend || !validCap) return;
          setPaidRequest(undefined);
          if (pendingReceipt) setUncertain(undefined);
          mutation.mutate({ key: draftKey, body: paidRequest, paid: true, cap: acceptsTokenCap ? cap ?? undefined : undefined,
            newAuthorization: pendingReceipt ? crypto.randomUUID() : undefined });
        }}>Authorize and interpret</Button>
      </>}>
      {adjustable && <label className="mb-3 block text-sm">Preview output tokens
        <input className="ml-2 rounded border bg-transparent p-2" type="number" min={1} max={maxOutputTokens}
          value={limit ?? Math.min(8192, maxOutputTokens)} aria-invalid={!validCap}
          onChange={event => setLimit(event.target.value)} />
        <span className="mt-1 block text-muted">Up to {maxOutputTokens.toLocaleString("en-US")}. A larger response can cost more and take longer.</span>
      </label>}
      <p className="mb-3 text-sm">The configured provider can charge for this single request. The price is unavailable. {allowanceText}</p>
      <p className="mb-3 text-sm">This sends the objective, constraints, references, selected attachment metadata, answers, and selected method and experiment preferences for interpretation.</p>
      <p className="whitespace-pre-wrap break-words text-sm">{paidRequest?.objective}</p>
    </Dialog>
    {truncated ? <Notice tone="warning">
      <p className="font-medium">The planner’s response was cut short</p>
      <p>Interpretation stopped before dataset preparation. Your draft is still here.
        {maxOutputTokens != null && ` The current preview has a ${(mutation.variables?.cap ?? maxOutputTokens).toLocaleString("en-US")}-token response limit.`}
        {adjustable && (mutation.variables?.cap ?? maxOutputTokens) < maxOutputTokens && " Increase Preview output tokens when you authorize the retry."}</p>
      <p className="mt-2">{preview ? "Review your answers below and select Update interpretation." :
        "Try focusing on one outcome and its success criteria, or retry the current draft."}
        {metered && " Another request needs your approval and may incur a charge."}</p>
      {!preview && onUnavailable && <button type="button" className="mt-2 underline" onClick={() => {
        const save = document.getElementById("save-research-objective");
        save?.focus({ preventScroll: true });
        save?.scrollIntoView?.({ block: "center" });
      }}>Go to “Save objective as pending”</button>}
      <details className="mt-2 text-xs text-muted">
        <summary>Request details</summary>
        <p>{truncated.detail}</p>
        <p className="break-all font-mono">{truncated.code} · {truncated.request_id}</p>
      </details>
    </Notice> : mutation.variables?.key === draftKey && mutation.error && <ProblemNotice error={mutation.error} />}
    {preview && <section aria-label="Objective interpretation" className="grid gap-3 border border-line p-4">
      <h2 className="font-semibold">Objective interpretation</h2>
      <p className="text-lg font-medium">{preview.intent}</p>
      {preview.problem !== preview.intent && <p>{preview.problem}</p>}
      <div className="grid gap-3 sm:grid-cols-2">
        {([
          ["Expected outcomes", preview.expected_outcomes],
          ["Success criteria", preview.success_criteria],
          ["Expected deliverables", preview.deliverables],
          ["Explicit constraints", [...new Set([...preview.declared_constraints, ...preview.explicit_constraint_quotes])]],
        ] as const).map(([label, items]) => items.length > 0 && <div key={label} className="research-brief">
          <h3 className="font-semibold">{label}</h3>
          <ul className="list-disc pl-5">{items.map((item, index) => <li key={index}>{item}</li>)}</ul>
        </div>)}
      </div>
      {Boolean(preview.inferred_constraints.length || preview.assumptions.length || preview.unspecified_information.length) &&
        <details className="research-options">
          <summary>Assumptions and open details</summary>
          {([
            ["Inferred constraints", preview.inferred_constraints],
            ["Assumptions", preview.assumptions],
            ["Unspecified information", preview.unspecified_information],
          ] as const).map(([label, items]) => items.length > 0 && <div key={label} className="mt-2">
            <h3 className="font-medium">{label}</h3>
            <ul className="list-disc pl-5">{items.map((item, index) => <li key={index}>{item}</li>)}</ul>
          </div>)}
        </details>}
      {questions.length > 0 ? <div id="objective-questions" tabIndex={-1} className="grid scroll-mt-24 gap-3">
        <h3 className="font-medium">Information needed to continue</h3>
        {questions.map(({ question, why_required }, index) => <Field key={question}
          label={question} htmlFor={`objective-clarification-${index}`} hint={why_required + " · " + answerLength(question).toLocaleString("en-US") + " / " + answerLimit.toLocaleString("en-US") + " characters"}
          error={answerLength(question) > answerLimit
            ? `Your full text is still here. Shorten it by ${(answerLength(question) - answerLimit).toLocaleString("en-US")} characters to fit the current server limit of ${answerLimit.toLocaleString("en-US")}.`
            : undefined}>
          <Textarea id={`objective-clarification-${index}`} rows={5} disabled={mutation.isPending}
            value={answers.get(question) ?? ""} onChange={event => {
              const next = event.target.value;
              setAnswers(value => new Map(value).set(question, next));
            }} />
        </Field>)}
        <Button type="button" variant="primary" className="w-fit" onClick={update}
          disabled={!canSend || overAnswerLimit || invalidAnswer}>Update interpretation</Button>
        {overAnswerLimit && <p className="text-sm text-muted">Add the remaining details to the objective to begin a new review.</p>}
      </div> : <p className="text-sm text-muted">No essential clarification is needed.</p>}
      <ResourceNeeds needs={preview.needs} />
      {priorAnswers.length > 0 && <div>
        <h3 className="font-medium">Your clarification answers</h3>
        <dl>{priorAnswers.map(item => <div key={item.question}><dt>{item.question}</dt><dd className="whitespace-pre-wrap break-words">{item.answer}</dd></div>)}</dl>
      </div>}

    </section>}
    {!preview && last && <p className="text-sm text-muted">The draft changed. Interpret it again to update the preview.</p>}
  </div>;
}
