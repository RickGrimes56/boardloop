import { daemonPort, startDaemon } from "@/lib/daemon";
import { redactPayload } from "@/lib/redact";

const allowed = new Set(["health", "state", "run", "cancel", "options", "config"]);
const maxBody = 65536;

async function proxy(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  if (path.length !== 1 || !allowed.has(path[0])) {
    return Response.json({ ok: false, error: "没有这个接口" }, { status: 404 });
  }
  let body: string | undefined;
  if (request.method !== "GET" && request.method !== "HEAD") {
    const read = await readBody(request);
    if (read instanceof Response) {
      return read;
    }
    body = read;
  }
  let upstream: Response;
  try {
    await startDaemon();
    const headers = new Headers();
    const contentType = request.headers.get("content-type");
    if (contentType) {
      headers.set("content-type", contentType);
    }
    upstream = await fetch(`http://127.0.0.1:${daemonPort()}/api/${path[0]}`, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : "驾驶舱服务没有起来";
    const text = message.startsWith("fetch failed") ? "驾驶舱服务没有起来。本机需要 Python 3.10+。" : message;
    return Response.json({ ok: false, error: text }, { status: 503 });
  }
  const upstreamType = upstream.headers.get("content-type") || "";
  if (!upstreamType.includes("application/json")) {
    const out = new Headers();
    if (upstreamType) {
      out.set("content-type", upstreamType);
    }
    out.set("cache-control", "no-store");
    return new Response(upstream.body, { status: upstream.status, headers: out });
  }
  const raw = await upstream.text();
  try {
    return Response.json(redactPayload(JSON.parse(raw)), {
      status: upstream.status,
      headers: { "cache-control": "no-store" },
    });
  } catch {
    return new Response(raw, {
      status: upstream.status,
      headers: { "content-type": upstreamType, "cache-control": "no-store" },
    });
  }
}

async function readBody(request: Request): Promise<string | Response> {
  const declared = request.headers.get("content-length");
  if (declared !== null) {
    const size = Number(declared);
    if (!Number.isFinite(size) || size < 0 || size > maxBody) {
      return Response.json({ ok: false, error: "请求太大" }, { status: 413 });
    }
  }
  if (!request.body) {
    return "";
  }
  const reader = request.body.getReader();
  const parts: Uint8Array[] = [];
  let total = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    if (!value) {
      continue;
    }
    total += value.byteLength;
    if (total > maxBody) {
      await reader.cancel();
      return Response.json({ ok: false, error: "请求太大" }, { status: 413 });
    }
    parts.push(value);
  }
  const merged = new Uint8Array(total);
  let offset = 0;
  for (const part of parts) {
    merged.set(part, offset);
    offset += part.byteLength;
  }
  return new TextDecoder().decode(merged);
}

export const GET = proxy;
export const POST = proxy;
