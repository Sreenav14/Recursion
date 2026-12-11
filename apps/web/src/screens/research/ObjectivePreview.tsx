import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useSession } from "../../api/session";
import { Button } from "../../components/ui/Button";
import { Field, Textarea } from "../../components/ui/Input";
import { ProblemNotice } from "../../components/ui/Notice";
import { useIdempotentAction } from "../../lib/idempotency";
import type { ObjectiveClarificationAnswer, ObjectiveInterpretation, ObjectiveInterpretationInput } from "../../lib/research";
import type { ProjectScope } from "../../lib/types";

export function ObjectivePreview({ scope, input, available, checking, metered, disabled, onReviewed, onUnavailable }: {
  scope: ProjectScope;
  input: ObjectiveInterpretationInput;
  available: boolean;
  checking: boolean;
  metered: boolean;
  disabled: boolean;
  onUnavailable?: (key: string) => void;
  onReviewed: (key: string, value: ObjectiveInterpretation, answers: ObjectiveClarificationAnswer[]) => void;
}) {
  const { client } = useSession();
  const idempotency = useIdempotentAction();
  const draftKey = JSON.stringify(input);
  const [last, setLast] = useState<{ key: string; value: ObjectiveInterpretation; answers: ObjectiveClarificationAnswer[] }>();
  const [answers, setAnswers] = useState(() => new Map<string, string>());
  const preview = last?.key === draftKey ? last.value : undefined;
  const priorAnswers = last?.key === draftKey ? last.answers : [];
  const mutation = useMutation({
    mutationFn: ({ body }: { key: string; body: ObjectiveInterpretationInput }) => idempotency.run(
      `objective-interpretation:${scope.workspaceId}:${scope.projectId}:${JSON.stringify(body)}`,
      key => client.interpretObjective(scope, body, key),
    ),
    onError: (_error, { key }) => onUnavailable?.(key),
    onSuccess: (value, { key, body }) => {
      setLast({ key, value, answers: body.clarification_answers ?? [] });
      onReviewed(key, value, body.clarification_answers ?? []);
      setAnswers(new Map());
    },
  });
  const questions = preview?.clarifying_questions ?? [];
  const canSend = available && !!input.objective && !disabled && !mutation.isPending;
  const overAnswerLimit = priorAnswers.length + questions.length > 6;
  const update = () => {
    const submitted = questions.map(({ question }) => ({ question, answer: answers.get(question)?.trim() ?? "" }));
    if (!canSend || overAnswerLimit || !submitted.length || submitted.some(item => !item.answer)) return;
    mutation.mutate({ key: draftKey, body: { ...input, clarification_answers: [...priorAnswers, ...submitted] } });
  };

  return <div className="grid gap-2">
    {!preview && <Button type="button" className="w-fit" disabled={!canSend}
      onClick={() => { if (canSend) mutation.mutate({ key: draftKey, body: input }); }}>Interpret objective</Button>}
    <p className="text-sm text-muted">{available
      ? "Sends this draft, your answers, supplied references, and scoped attachment metadata to the no-cost planner. It does not send attachment contents or start research."
      : checking ? "Checking planner availability."
        : metered ? "The configured planner is metered. No interpretation-only spending approval is available. You can save the objective as pending."
          : "A verified no-cost planner is not available for preview. You can save the objective as pending."}</p>
    {mutation.isPending && mutation.variables?.key === draftKey && <p role="status">Interpreting objective.</p>}
    {mutation.variables?.key === draftKey && mutation.error && <ProblemNotice error={mutation.error} />}
    {preview && <section aria-label="Objective interpretation" className="grid gap-3 border border-line p-4">
      <h2 className="font-semibold">Objective interpretation</h2>
      <p><span className="font-medium">Intent:</span> {preview.intent}</p>
      <p><span className="font-medium">Problem:</span> {preview.problem}</p>
      {([
        ["Expected outcomes", preview.expected_outcomes],
        ["Expected deliverables", preview.deliverables],
        ["Explicit constraints", [...new Set([...preview.declared_constraints, ...preview.explicit_constraint_quotes])]],
        ["Inferred constraints", preview.inferred_constraints],
        ["Assumptions", preview.assumptions],
        ["Unspecified information", preview.unspecified_information],
        ["Success criteria", preview.success_criteria],
      ] as const).map(([label, items]) => <div key={label}>
        <h3 className="font-medium">{label}</h3>
        {items.length ? <ul className="list-disc pl-5">{items.map((item, index) => <li key={index}>{item}</li>)}</ul>
          : <p className="text-sm text-muted">None identified.</p>}
      </div>)}
      {priorAnswers.length > 0 && <div>
        <h3 className="font-medium">Your clarification answers</h3>
        <dl>{priorAnswers.map(item => <div key={item.question}><dt>{item.question}</dt><dd>{item.answer}</dd></div>)}</dl>
      </div>}
      {questions.length > 0 ? <div className="grid gap-3">
        <h3 className="font-medium">Information needed to continue</h3>
        {questions.map(({ question, why_required }, index) => <Field key={question}
          label={question} htmlFor={`objective-clarification-${index}`} hint={why_required}>
          <Textarea id={`objective-clarification-${index}`} maxLength={600} rows={2} disabled={mutation.isPending}
            value={answers.get(question) ?? ""} onChange={event => {
              const next = event.target.value;
              setAnswers(value => new Map(value).set(question, next));
            }} />
        </Field>)}
        <Button type="button" className="w-fit" onClick={update}
          disabled={!canSend || overAnswerLimit || questions.some(item => !answers.get(item.question)?.trim())}>Update interpretation</Button>
        {overAnswerLimit && <p className="text-sm text-muted">Add the remaining details to the objective to begin a new review.</p>}
      </div> : <p className="text-sm text-muted">No essential clarification is needed.</p>}
      <p className="text-sm text-muted">The original objective and choices are unchanged. Saving the plan keeps this interpretation and your answers.</p>
    </section>}
    {!preview && last && <p className="text-sm text-muted">The draft changed. Interpret it again to update the preview.</p>}
  </div>;
}
