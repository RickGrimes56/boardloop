import { daemonPort, startDaemon } from "@/lib/daemon";

const allowed = new Set(["health", "state", "events", "run", "cancel", "options", "config"]);

async function proxy(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  if (path.length !== 1 || !allowed.has(path[0])) {
    return Response.json({ ok: false, error: "没有这个接口" }, { status: 404 });
  }
  let body: string | undefined;
  if (request.method !== "GET" && request.method !== "HEAD") {
    body = await request.text();
    if (body.length > 65536) {
      return Response.json({ ok: false, error: "请求太大" }, { status: 413 });
    }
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
  const out = new Headers();
  const upstreamType = upstream.headers.get("content-type");
  if (upstreamType) {
    out.set("content-type", upstreamType);
  }
  out.set("cache-control", "no-store");
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export const GET = proxy;
export const POST = proxy;
