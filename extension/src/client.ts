export type Project = {
  id: number;
  name: string;
  instructions: string;
  share: boolean;
};
export type Mode = "local" | "auto" | "cloud";
export type Source = {
  filename: string;
  language: string;
  code: string;
  action: "fix" | "ask" | "explain";
};
export type Turn = {
  id: number;
  prompt: string;
  answer: string;
  meta: Meta;
  rating?: number;
  edited?: number;
};
export type Meta = {
  id: number;
  model: string;
  mode: Mode;
  reason: string;
  usage?: { total_tokens: number };
  cost: number | null;
  task?: string;
  editorAction?: string;
};
export type Config = {
  name: string;
  provider: string;
  hasKey: boolean;
  local: string;
  cloud: string;
};
export type Suggestion = { id: string; model: string; text: string };
export type Stats = {
  usd: number | null;
  tokens: number | null;
  missing: number;
  unpriced: number;
};
export function saved(s: Stats) {
  if (s.usd != null && !s.unpriced)
    return "$" + s.usd.toFixed(s.usd !== 0 && Math.abs(s.usd) < 0.01 ? 5 : 2);
  if (s.tokens != null)
    return (
      s.tokens.toLocaleString("en-US") + " tokens" + (s.missing ? "*" : "")
    );
  return "—";
}
export function protectedFile(name: string) {
  return /^(?:\.env(?:\..*)?|\.npmrc|\.netrc|\.pypirc|id_(rsa|ed25519)|credentials(?:\.json)?|secrets?\..*)$|\.(?:pem|key|pfx|p12|jks)$/i.test(
    name,
  );
}
export function replacement(answer: string) {
  const blocks = [...answer.matchAll(/\x60{3}[^\n]*\n([\s\S]*?)\r?\n\x60{3}/g)];
  if (blocks.length === 1) return blocks[0][1];
  return answer.includes("\x60\x60\x60") ? "" : answer;
}
export function inlineWindow(before: string, after: string) {
  return { prefix: before.slice(-1400), suffix: after.slice(0, 400) };
}
export async function consume(
  body: ReadableStream<Uint8Array>,
  delta: (s: string) => void,
): Promise<Meta> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let pending = "",
    meta: Meta | undefined;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      pending += decoder.decode(value, { stream: true });
      const lines = pending.split(/\r?\n/);
      pending = lines.pop()!;
      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        const data = line.slice(5).trim();
        if (data === "[DONE]") {
          if (meta) return meta;
          break;
        }
        const packet = JSON.parse(data);
        if (packet.error) throw Error(packet.error.message);
        const part = packet.choices?.[0]?.delta?.content;
        if (part) delta(part);
        if (packet.tokenwise) meta = packet.tokenwise;
      }
    }
    throw Error("Incomplete stream. Reopen the chat to check the last reply.");
  } finally {
    reader.releaseLock();
  }
}
export class Client {
  constructor(private port: () => number) {}
  get base() {
    return "http://127.0.0.1:" + this.port();
  }
  private async request(
    path: string,
    method: string,
    body?: unknown,
    signal?: AbortSignal,
  ) {
    const timeout = AbortSignal.timeout(
      path.includes("completions") ? 180000 : 9000,
    );
    const ctl = new AbortController();
    const abort = () => ctl.abort();
    signal?.addEventListener("abort", abort, { once: true });
    timeout.addEventListener("abort", abort, { once: true });
    if (signal?.aborted) ctl.abort();
    let response: Response;
    try {
      response = await fetch(this.base + path, {
        method,
        signal: ctl.signal,
        redirect: "error",
        headers: { "Content-Type": "application/json", "X-TokenWise": "1" },
        body: JSON.stringify(body),
      });
    } catch {
      if (signal?.aborted) throw Error("Stopped.");
      throw Error(
        timeout.aborted
          ? "TokenWise request timed out."
          : "Cannot reach TokenWise. Start the backend on " +
              this.base +
              " and retry.",
      );
    }
    if (!response.ok) {
      const result = (await response.json().catch(() => null)) as any;
      throw Error(
        result?.detail ||
          result?.error?.message ||
          "TokenWise error " + response.status,
      );
    }
    return response;
  }
  async get<T>(path: string) {
    return (await (await this.request(path, "GET")).json()) as T;
  }
  async write<T>(
    path: string,
    data: unknown,
    method = "POST",
    signal?: AbortSignal,
  ) {
    return (await (await this.request(path, method, data, signal)).json()) as T;
  }
  async stream(data: unknown, signal: AbortSignal, delta: (s: string) => void) {
    const res = await this.request(
      "/v1/chat/completions",
      "POST",
      data,
      signal,
    );
    if (!res.body) throw Error("No answer stream.");
    return consume(res.body as ReadableStream<Uint8Array>, delta);
  }
}
