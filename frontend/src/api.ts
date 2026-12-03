import type { ChatResult, Step } from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function login(username: string, password: string): Promise<string> {
  const response = await fetch("/v1/auth/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ username, password }),
  });
  if (!response.ok) {
    throw new ApiError(
      response.status,
      response.status === 401 ? "Incorrect username or password." : `Login failed (${response.status}).`,
    );
  }
  return (await response.json()).access_token as string;
}

async function errorFor(response: Response): Promise<ApiError> {
  if (response.status === 401) {
    return new ApiError(401, "Your session has expired. Please sign in again.");
  }
  if (response.status === 429) {
    const wait = response.headers.get("Retry-After");
    return new ApiError(429, `You're asking questions quickly. Try again in ${wait ?? "a few"} seconds.`);
  }
  if (response.status === 422) {
    return new ApiError(422, "Questions must be between 3 and 500 characters.");
  }
  return new ApiError(response.status, `Something went wrong (${response.status}). Please try again.`);
}

/**
 * POST /v1/chat/stream and read its Server-Sent Events.
 * EventSource only supports GET without headers, so we read the stream with fetch.
 */
export async function streamChat(
  question: string,
  threadId: string | null,
  token: string,
  onStep: (step: Step) => void,
): Promise<ChatResult> {
  const response = await fetch("/v1/chat/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: JSON.stringify({ question, thread_id: threadId ?? undefined }),
  });
  if (!response.ok || !response.body) {
    throw await errorFor(response);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let boundary: number;
    while ((boundary = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);

      let event = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7).trim();
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (!data) continue;
      const payload = JSON.parse(data);

      if (event === "step") onStep(payload as Step);
      else if (event === "result") return payload as ChatResult;
      else if (event === "error") throw new ApiError(502, payload.detail ?? "The language model is unavailable.");
    }
  }
  throw new ApiError(500, "The answer stream ended unexpectedly. Please try again.");
}
