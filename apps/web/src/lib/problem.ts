/** RFC 9457 problem details, the API's only error shape (spec §4.1). */

export interface ProblemFieldError {
  loc: string[];
  msg: string;
  type: string;
}

export interface ProblemDetails {
  type: string;
  title: string;
  status: number;
  detail: string;
  code: string;
  request_id: string;
  errors?: ProblemFieldError[];
}

export class ApiError extends Error {
  readonly problem: ProblemDetails;

  constructor(problem: ProblemDetails) {
    super(problem.detail);
    this.name = "ApiError";
    this.problem = problem;
  }

  get status(): number {
    return this.problem.status;
  }

  get code(): string {
    return this.problem.code;
  }

  /** 422 field errors keyed by the final loc segment, e.g. `protocol_id`. */
  fieldErrors(): Record<string, string> {
    const out: Record<string, string> = {};
    for (const err of this.problem.errors ?? []) {
      const field = err.loc[err.loc.length - 1];
      if (field) out[field] = err.msg;
    }
    return out;
  }
}

export function isProblem(value: unknown): value is ProblemDetails {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.status === "number" &&
    typeof v.code === "string" &&
    typeof v.detail === "string" &&
    typeof v.request_id === "string"
  );
}

/** Wrap a non-API failure (network down, unreadable body) as an ApiError. */
export function networkProblem(detail: string): ApiError {
  return new ApiError({
    type: "about:blank",
    title: "Network Error",
    status: 0,
    detail,
    code: "NETWORK_ERROR",
    request_id: "unavailable",
  });
}
