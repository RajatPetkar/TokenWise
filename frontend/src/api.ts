export const projectQuery = (project?: number) =>
  project ? "?project_id=" + project : "";
export type Mode = "local" | "cloud";
export type ChatMode = Mode | "auto";
export type Profile = {
  id: string;
  name: string;
  cloud: string;
  hasKey: boolean;
  inputPrice: number | null;
  outputPrice: number | null;
};
export type Config = Profile & {
  local: string;
  provider: string;
  providers: Profile[];
};
export type Chat = { id: string; title: string };
export type Meta = {
  mode: ChatMode;
  requestedMode?: ChatMode;
  elapsedMs?: number;
  fallback?: boolean;
  provider?: string;
  model: string;
  reason: string;
  cost: number | null;
  usage: { total_tokens: number } | null;
  id?: number;
  memoryIds?: number[];
  learned?: string;
  savedExample?: boolean;
  task?: string;
  trainingRun?: number;
};
export type Turn = {
  id: number;
  prompt: string;
  answer: string;
  meta: Meta;
  rating: number;
  edited: number;
  savedExample?: boolean;
};

async function request(path: string, init?: RequestInit) {
  const response = await fetch(path, init);
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw Error(
      data?.error?.message ||
        data?.detail ||
        "Request failed. Check the TokenWise server.",
    );
  }
  return response;
}
export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  return (await request("/api/" + path, init)).json();
}

export async function complete(
  chat: string,
  mode: ChatMode,
  prompt: string,
  signal: AbortSignal,
  append: (text: string) => void,
  retry?: number,
  provider?: string,
  project?: number,
) {
  const response = await request("/v1/chat/completions", {
    method: "POST",
    signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      model: mode,
      conversation_id: chat,
      project_id: project || undefined,
      stream: true,
      messages: [{ role: "user", content: prompt }],
      retry_of: retry,
      expected_provider: mode !== "local" ? provider : undefined,
    }),
  });
  const reader = response
    .body!.pipeThrough(new TextDecoderStream())
    .getReader();
  let pending = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    pending += value;
    const lines = pending.split("\n");
    pending = lines.pop()!;
    for (const line of lines) {
      if (!line.startsWith("data: ") || line.trim() === "data: [DONE]")
        continue;
      const packet = JSON.parse(line.slice(6));
      if (packet.error) throw Error(packet.error.message);
      const part = packet.choices[0]?.delta.content;
      if (part) append(part);
      if (packet.tokenwise) return packet.tokenwise as Meta;
    }
  }
  throw Error("Stream interrupted before completion. Please retry.");
}
