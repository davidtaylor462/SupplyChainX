import type { components } from "./schema";

type Schemas = components["schemas"];
export type RunDetail = Schemas["RunDetail"];
export type RunSummary = Schemas["RunSummaryOut"];
export type StrategyOption = Schemas["StrategyOut"];
export type StrategyName = StrategyOption["plan"]["strategy"];
export type Step = Schemas["StepOut"];
export type Evidence = Schemas["Evidence"];
export type Recommendation = Schemas["Recommendation"];
export type Decision = Schemas["Decision"];
export type Disruption = { supplier_id: string; po_ids: string[]; delay_days: number };
export type Role = "viewer" | "planner" | "approver";
export type InventoryRisk = Schemas["InventoryRisk"];
export type Supplier = Schemas["SupplierOut"];
export type Order = Schemas["OrderOut"];

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

export type Session = { token: string; role: Role };
const KEY = "scx-session";

export function session(): Session | null {
  const raw = typeof window === "undefined" ? null : window.sessionStorage.getItem(KEY);
  return raw ? (JSON.parse(raw) as Session) : null;
}

export function signOut(): void {
  window.sessionStorage.removeItem(KEY);
  window.location.assign("/login");
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const token = session()?.token;
  const response = await fetch(`/api${path}`, {
    ...init,
    headers: {
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });
  if (response.ok) return response;
  const body = await response.json().catch(() => ({}));
  const detail = Array.isArray(body.detail)
    ? body.detail.map((e: { loc: string[]; msg: string }) => `${e.loc.at(-1)}: ${e.msg}`).join("; ")
    : (body.detail ?? response.statusText);
  if (response.status === 401 && path !== "/auth/login") signOut();
  throw new ApiError(response.status, body.code ?? "error", detail);
}

export async function get<T>(path: string): Promise<T> {
  return (await request(path)).json() as Promise<T>;
}

export async function post<T>(path: string, body?: unknown): Promise<T> {
  const init = { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) };
  return (await request(path, init)).json() as Promise<T>;
}

export async function signIn(username: string, password: string): Promise<void> {
  const result = await post<Session>("/auth/login", { username, password });
  window.sessionStorage.setItem(KEY, JSON.stringify(result));
}

/** Call onEvent for each progress event until the server ends the stream. */
export async function watchRun(id: string, onEvent: () => void, signal: AbortSignal): Promise<void> {
  const reader = (await request(`/runs/${id}/events`, { signal })).body!.getReader();
  for (;;) {
    const { done } = await reader.read();
    if (done) return;
    onEvent();
  }
}
