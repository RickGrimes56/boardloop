import { fallbackOptions } from "@/lib/catalog";
import type { BoardDraft, BoardOptions, BoardState } from "@/lib/types";

const allowed = new Set(["health", "state", "events", "run", "cancel", "options", "config"]);
const actions = new Set(["doctor", "build", "flash", "serial", "loop"]);
const maxBoxes = 200;
const maxStreams = 24;
const maxPosts = 80;
const postWindowMs = 10_000;
const cookieName = "boardloop_demo";

type Listener = {
  boxId: string;
  send: (chunk: string) => void;
};

type Sandbox = {
  id: string;
  touched: number;
  revision: number;
  draft: BoardDraft;
  logs: Record<string, string>;
  action: string;
};

const boxes = new Map<string, Sandbox>();
const listeners: Listener[] = [];
const posts: number[] = [];

const chipValues = new Set(fallbackOptions.chips.map((item) => item.value));
const modeValues = new Set(fallbackOptions.modes.map((item) => item.value));
const buildValues = new Set(fallbackOptions.builds.map((item) => item.value));
const interfaceValues = new Set(fallbackOptions.interfaces.map((item) => item.value));
const expectValues = new Set(fallbackOptions.expects.map((item) => item.value));
const baudValues = new Set(fallbackOptions.bauds);

export async function handlePublic(request: Request, path: string[]): Promise<Response> {
  if (path.length !== 1 || !allowed.has(path[0])) {
    return json({ ok: false, error: "没有这个接口" }, 404);
  }
  const { box, cookie } = takeBox(request);
  const name = path[0];
  if (request.method === "GET" && name === "events") {
    const stream = openStream(box);
    if (!stream) {
      return finish(json({ ok: false, error: "同时看的人太多，请稍后再开" }, 429), cookie);
    }
    return finish(
      new Response(stream, {
        headers: {
          "content-type": "text/event-stream; charset=utf-8",
          "cache-control": "private, no-store",
        },
      }),
      cookie,
    );
  }
  if (request.method === "GET") {
    if (name === "health") {
      return finish(json({ ok: true, mode: "demo" }, 200), cookie);
    }
    if (name === "state") {
      return finish(json(render(box), 200), cookie);
    }
    if (name === "options") {
      return finish(json(optionsFor(box), 200), cookie);
    }
    return finish(json({ ok: false, error: "没有这个接口" }, 404), cookie);
  }
  if (request.method !== "POST") {
    return finish(json({ ok: false, error: "没有这个接口" }, 405), cookie);
  }
  if (!allowPost()) {
    return finish(json({ ok: false, error: "点得太快了，稍等一下" }, 429), cookie);
  }
  if (name === "cancel") {
    return finish(json({ ok: true }, 200), cookie);
  }
  if (name === "config" || name === "run") {
    return finish(applyPost(box, name, await awaitText(request)), cookie);
  }
  return finish(json({ ok: false, error: "没有这个接口" }, 404), cookie);
}

function applyPost(box: Sandbox, name: string, parsed: { error?: string; body?: unknown }): Response {
  if (parsed.error) {
    return json({ ok: false, error: parsed.error }, parsed.error === "请求太大" ? 413 : 400);
  }
  if (name === "config") {
    const draft = readDraft(parsed.body);
    if (typeof draft === "string") {
      return json({ ok: false, error: draft }, 400);
    }
    box.draft = draft;
    box.revision += 1;
    box.touched = Date.now();
    const state = render(box);
    publish(box, state);
    return json({ ok: true, state }, 200);
  }
  const action = String((parsed.body as { action?: unknown } | undefined)?.action || "");
  if (!actions.has(action)) {
    return json({ ok: false, error: "没有这个动作" }, 400);
  }
  box.action = action;
  box.revision += 1;
  box.touched = Date.now();
  const state = render(box, action);
  publish(box, state);
  return json({ ok: true, runId: state.run?.id || "demo" }, 202);
}

async function awaitText(request: Request): Promise<{ error?: string; body?: unknown }> {
  const text = await request.text();
  if (text.length > 4096) {
    return { error: "请求太大" };
  }
  if (!text) {
    return { body: {} };
  }
  try {
    const body = JSON.parse(text) as unknown;
    if (!body || typeof body !== "object" || Array.isArray(body)) {
      return { error: "请求体必须是对象" };
    }
    return { body };
  } catch {
    return { error: "请求体不是 JSON" };
  }
}

function takeBox(request: Request): { box: Sandbox; cookie: string | null } {
  const current = readCookie(request);
  const found = current ? boxes.get(current) : undefined;
  if (found) {
    found.touched = Date.now();
    return { box: found, cookie: null };
  }
  while (boxes.size >= maxBoxes) {
    let oldest: Sandbox | null = null;
    for (const box of boxes.values()) {
      if (!oldest || box.touched < oldest.touched) {
        oldest = box;
      }
    }
    if (!oldest) {
      break;
    }
    boxes.delete(oldest.id);
    dropListeners(oldest.id);
  }
  const id = crypto.randomUUID().replaceAll("-", "");
  const box: Sandbox = {
    id,
    touched: Date.now(),
    revision: 1,
    draft: { ...fallbackOptions.current },
    logs: { doctor: "", build: "", flash: "", serial: "" },
    action: "",
  };
  boxes.set(id, box);
  const secure = new URL(request.url).protocol === "https:" ? "; Secure" : "";
  return {
    box,
    cookie: `${cookieName}=${id}; Path=/; HttpOnly; SameSite=Lax; Max-Age=86400${secure}`,
  };
}

function readCookie(request: Request): string {
  const header = request.headers.get("cookie") || "";
  for (const part of header.split(";")) {
    const [name, value] = part.trim().split("=");
    if (name === cookieName && value && /^[a-f0-9]{32}$/.test(value)) {
      return value;
    }
  }
  return "";
}

function readDraft(body: unknown): BoardDraft | string {
  const raw = body as Record<string, unknown>;
  const chip = String(raw.chip || "");
  const target = String(raw.target || "");
  const build = String(raw.build || "");
  const iface = String(raw.interface || "");
  const expect = String(raw.expect || "");
  const port = String(raw.port || "auto");
  const vendor = String(raw.vendorCfg || "");
  const svd = String(raw.svd || "");
  const baud = Number(raw.baud);
  if (!chipValues.has(chip)) {
    return "请从菜单里选一颗芯片";
  }
  if (!modeValues.has(target)) {
    return "请选择接到板子还是只在电脑上仿真";
  }
  if (!buildValues.has(build)) {
    return "请从菜单里选构建方式";
  }
  if (!interfaceValues.has(iface)) {
    return "请从菜单里选下载器";
  }
  if (!expectValues.has(expect)) {
    return "请从菜单里选串口要看到的字";
  }
  if (!baudValues.has(baud)) {
    return "请从菜单里选波特率";
  }
  if (port !== "auto") {
    return "这个页面不能打开你电脑上的串口";
  }
  if (vendor && vendor !== "none") {
    return "这个页面读不到厂家脚本。把 .cfg 放进你自己的工程，由本机插件使用。";
  }
  if (svd && svd !== "none") {
    return "这个页面读不到 SVD。把文件放进你自己的工程，由本机插件使用。";
  }
  return {
    chip,
    target,
    build,
    interface: iface,
    port: "auto",
    baud,
    expect,
    vendorCfg: "",
    svd: "",
  };
}

function optionsFor(box: Sandbox): BoardOptions {
  return { ...fallbackOptions, current: { ...box.draft } };
}

function render(box: Sandbox, action = ""): BoardState {
  if (action === "loop" || action === "doctor") {
    box.logs.doctor = "这是公开演示，没有检查你电脑上的编译器。\n装上插件后，Agent 会在你的工程里做体检。\n";
  }
  if (action === "loop" || action === "build") {
    box.logs.build = "演示：没有调用编译器，也没有生成 elf。\n";
  }
  if (action === "loop" || action === "flash") {
    box.logs.flash = "演示：没有连接下载器，没有写进芯片。\n";
  }
  if (action === "loop" || action === "serial") {
    box.logs.serial = "[alive] tick=1\nwave sine=0.00 tri=0.25 sq=1\n";
  }
  const chip = fallbackOptions.chips.find((item) => item.value === box.draft.chip);
  const steps = [
    ["doctor", "体检"],
    ["build", "编译"],
    ["flash", "烧录"],
    ["serial", "串口"],
  ].map(([id, label]) => ({
    id,
    label,
    status: box.logs[id] ? "sim" : "idle",
    ms: box.logs[id] ? 1 : null,
    evidence: box.logs[id] ? "演示" : "",
  }));
  return {
    revision: box.revision,
    root: "firmware/heartbeat",
    project: {
      name: "heartbeat",
      chip: box.draft.chip,
      cpu: chip?.cpu || "",
      target: box.draft.target,
      backend: "native",
      discovered: false,
      root: "firmware/heartbeat",
    },
    configError: "",
    hints: ["这个页面是公开演示。编译、烧录和 COM 口在你装进 Cursor 的插件里进行。"],
    ports: ["auto"],
    run: box.action
      ? { id: "demo", action: box.action, status: "sim", step: "serial", actor: "user" }
      : null,
    steps,
    memory: box.logs.build
      ? {
          flash: { used: 18432, size: 65536, pct: 28 },
          ram: { used: 4096, size: 20480, pct: 20 },
        }
      : null,
    logs: { ...box.logs },
    errors: [],
    warnings: [],
    serial: {
      verdict: box.logs.serial ? "ok" : "idle",
      simulated: true,
      detail: box.logs.serial ? "[alive] tick=1" : "",
      lines: box.logs.serial ? ["[alive] tick=1", "wave sine=0.00 tri=0.25 sq=1"] : [],
      wave: box.logs.serial
        ? [
            { sine: 0, tri: 0.25, sq: 1 },
            { sine: 0.5, tri: 0.5, sq: 1 },
            { sine: 1, tri: 0.75, sq: 0 },
          ]
        : [],
    },
  };
}

function publish(box: Sandbox, state: BoardState) {
  const chunk = `event: state\ndata: ${JSON.stringify(state)}\n\n`;
  for (const listener of listeners) {
    if (listener.boxId === box.id) {
      listener.send(chunk);
    }
  }
}

function openStream(box: Sandbox): ReadableStream<Uint8Array> | null {
  if (listeners.length >= maxStreams) {
    return null;
  }
  const encoder = new TextEncoder();
  let listener: Listener | null = null;
  let timer: ReturnType<typeof setInterval> | null = null;
  return new ReadableStream({
    start(controller) {
      const send = (chunk: string) => {
        try {
          controller.enqueue(encoder.encode(chunk));
        } catch {
          close();
        }
      };
      listener = { boxId: box.id, send };
      listeners.push(listener);
      send(`event: state\ndata: ${JSON.stringify(render(box))}\n\n`);
      timer = setInterval(() => send(": ping\n\n"), 15000);
    },
    cancel() {
      close();
    },
  });

  function close() {
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
    if (listener) {
      const index = listeners.indexOf(listener);
      if (index >= 0) {
        listeners.splice(index, 1);
      }
      listener = null;
    }
  }
}

function dropListeners(boxId: string) {
  for (let index = listeners.length - 1; index >= 0; index -= 1) {
    if (listeners[index]?.boxId === boxId) {
      listeners.splice(index, 1);
    }
  }
}

function allowPost(): boolean {
  const now = Date.now();
  while (posts.length && posts[0] < now - postWindowMs) {
    posts.shift();
  }
  if (posts.length >= maxPosts) {
    return false;
  }
  posts.push(now);
  return true;
}

function finish(response: Response, cookie: string | null): Response {
  const headers = new Headers(response.headers);
  headers.set("cache-control", "private, no-store");
  if (cookie) {
    headers.append("set-cookie", cookie);
  }
  return new Response(response.body, { status: response.status, headers });
}

function json(payload: unknown, status: number): Response {
  return Response.json(payload, { status, headers: { "cache-control": "private, no-store" } });
}
