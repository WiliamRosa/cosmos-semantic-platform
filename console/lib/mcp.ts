// "Test the connection" (DEC-107): the console asks a sample question over the MCP endpoint
// agents use, as the signed-in user. It sends the console's own credential (never another one),
// so the server applies the same authentication, row filters and agent policies as for any agent,
// and audits the answer on the `mcp` channel. Read-only: it calls `verified_questions`,
// `list_members` and `query` only.

import {
  initializedMessage,
  initializeMessage,
  rpcResponse,
  sampleQuestion,
  type SampleQuestion,
  toolCallMessage,
  toolOutcome,
} from "./agent-config";
import { authHeaders, MCP_ENDPOINT, type QueryResult } from "./api";

export class McpError extends Error {
  constructor(
    public status: number | null,
    message: string,
  ) {
    super(message);
  }
}

export type ConnectionTest =
  | { ok: true; sample: SampleQuestion; result: QueryResult; ms: number }
  | {
      ok: false;
      sample: SampleQuestion | null;
      /** `network`: unreachable or blocked by the browser; `http`: refused with `status`; `tool`: the tool said no. */
      stage: "network" | "http" | "tool";
      status: number | null;
      error: string;
    };

async function detail(response: Response): Promise<string> {
  try {
    const body = await response.json();
    return body.detail ?? body.error ?? response.statusText;
  } catch {
    return response.statusText;
  }
}

/**
 * Opens an MCP session on this console's own server as the signed-in user, asks the sample
 * question and closes the session.
 */
export async function testConnection(url: string = MCP_ENDPOINT): Promise<ConnectionTest> {
  const started = performance.now();
  const base = {
    ...(await authHeaders()),
    Accept: "application/json, text/event-stream",
    "Content-Type": "application/json",
  };
  let headers: Record<string, string> = base;
  let nextId = 2;
  let sample: SampleQuestion | null = null;

  async function post(message: object, id: number | null): Promise<Record<string, unknown> | null> {
    const response = await fetch(url, { method: "POST", headers, body: JSON.stringify(message) });
    if (!response.ok) throw new McpError(response.status, await detail(response));
    if (id === null) return null;
    return rpcResponse(await response.text(), id);
  }

  async function call(tool: string, args: Record<string, unknown>): Promise<Record<string, unknown>> {
    const id = nextId++;
    const outcome = toolOutcome(await post(toolCallMessage(id, tool, args), id));
    if (!outcome.ok) throw new McpError(null, outcome.error);
    return outcome.value;
  }

  try {
    const init = await fetch(url, {
      method: "POST",
      headers,
      body: JSON.stringify(initializeMessage("console")),
    });
    if (!init.ok) throw new McpError(init.status, await detail(init));
    const answer = rpcResponse(await init.text(), 1);
    const result = answer?.result as { protocolVersion?: string } | undefined;
    if (!result) throw new McpError(null, "the server did not answer the MCP initialize request");
    const session = init.headers.get("mcp-session-id");
    headers = {
      ...base,
      ...(session ? { "Mcp-Session-Id": session } : {}),
      ...(result.protocolVersion ? { "Mcp-Protocol-Version": result.protocolVersion } : {}),
    };
    try {
      await post(initializedMessage(), null);
      const verified = (await call("verified_questions", {})).verified_questions as Parameters<
        typeof sampleQuestion
      >[0];
      sample = sampleQuestion(verified, null);
      if (!sample) {
        const members = (await call("list_members", {})).metrics as { name: string }[];
        sample = sampleQuestion(null, members);
      }
      if (!sample) throw new McpError(null, "the model has no metric to ask for");
      const answered = (await call("query", sample.request)) as unknown as QueryResult;
      return { ok: true, sample, result: answered, ms: Math.round(performance.now() - started) };
    } finally {
      if (session) {
        // Close the session; a server that keeps it until it times out is fine too.
        fetch(url, { method: "DELETE", headers }).catch(() => undefined);
      }
    }
  } catch (exc) {
    if (exc instanceof McpError) {
      const stage = exc.status === null ? "tool" : "http";
      return { ok: false, sample, stage, status: exc.status, error: exc.message };
    }
    // fetch itself failed: the server is unreachable, or a browser policy (CORS) blocked it.
    const error = exc instanceof Error ? exc.message : String(exc);
    return { ok: false, sample, stage: "network", status: null, error };
  }
}
