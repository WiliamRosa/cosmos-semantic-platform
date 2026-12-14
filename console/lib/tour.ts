// The guided tour of the Get started page (DEC-111): five steps through the console, each done
// from the server's own state where it has one (GET /v1/console/onboarding) and otherwise from
// what this browser has seen. The memory is per browser (localStorage), holds only which steps
// were seen and whether the tour is hidden, never a query, a value or a credential, and every
// access is guarded: without storage the tour still shows, it only forgets.
//
// No imports, so tests/test_console_tour.py can run this file with Node as it is.

export type TourStepId = "catalog" | "explore" | "why" | "agent" | "health";
export const TOUR_STEPS: TourStepId[] = ["catalog", "explore", "why", "agent", "health"];

/** The steps this browser marks itself; the others come from the server only. */
export type Seen = "catalog" | "why" | "health";

export interface TourMemory {
  dismissed: boolean;
  seen: Partial<Record<Seen, true>>;
}

export interface TourStep {
  id: TourStepId;
  done: boolean;
  /** Why it counts as done: the server's state, or this browser. */
  by: "server" | "browser" | null;
  /** The first step not done yet. */
  next: boolean;
}

/** The subset of an onboarding step the tour reads. */
export interface ServerStep {
  id: string;
  state: "done" | "todo" | "unavailable";
}

const STORAGE = "cosmos.tour";
const SEEN: Seen[] = ["catalog", "why", "health"];

/** Reads a stored memory; anything malformed is treated as nothing stored. */
export function parseTour(raw: string | null): TourMemory {
  const empty: TourMemory = { dismissed: false, seen: {} };
  if (!raw) return empty;
  try {
    const data = JSON.parse(raw) as { dismissed?: unknown; seen?: unknown };
    const seen: TourMemory["seen"] = {};
    if (data.seen && typeof data.seen === "object") {
      for (const id of SEEN) if ((data.seen as Record<string, unknown>)[id] === true) seen[id] = true;
    }
    return { dismissed: data.dismissed === true, seen };
  } catch {
    return empty;
  }
}

/**
 * The five steps, in order, each from the most direct evidence there is:
 * - catalog: this browser opened a metric in the Catalog;
 * - explore: an audited answer on the server; this browser's answers only when the server keeps
 *   no audit log (an answer shown in the console always comes with its "Why this number?" chain);
 * - why: this browser showed a "Why this number?" chain;
 * - agent: an AI agent's audited answer over MCP (the server alone knows);
 * - health: this browser opened the Checks page (/health/), or the server has a recorded check run.
 */
export function tourSteps(server: ServerStep[], memory: TourMemory): TourStep[] {
  const state = (id: string) => server.find((s) => s.id === id)?.state ?? "unavailable";
  const seen = memory.seen;
  const rules: Record<TourStepId, () => TourStep["by"]> = {
    catalog: () => (seen.catalog ? "browser" : null),
    explore: () => {
      const answers = state("first_answer");
      if (answers === "done") return "server";
      return answers === "unavailable" && seen.why ? "browser" : null;
    },
    why: () => (seen.why ? "browser" : null),
    agent: () => (state("agent_connected") === "done" ? "server" : null),
    health: () => (seen.health ? "browser" : state("checks") === "done" ? "server" : null),
  };
  const steps: TourStep[] = TOUR_STEPS.map((id) => {
    const by = rules[id]();
    return { id, done: by !== null, by, next: false };
  });
  const first = steps.find((s) => !s.done);
  if (first) first.next = true;
  return steps;
}

export function readTour(): TourMemory {
  try {
    return parseTour(localStorage.getItem(STORAGE));
  } catch {
    return parseTour(null);
  }
}

function write(memory: TourMemory): void {
  try {
    localStorage.setItem(STORAGE, JSON.stringify(memory));
  } catch {
    /* not remembered */
  }
}

/** Records that this browser has seen a step's page. */
export function markTour(id: Seen): void {
  const memory = readTour();
  if (memory.seen[id]) return;
  write({ ...memory, seen: { ...memory.seen, [id]: true } });
}

export function setTourDismissed(dismissed: boolean): TourMemory {
  const memory = { ...readTour(), dismissed };
  write(memory);
  return memory;
}
