import { spawn } from "node:child_process";
import net from "node:net";
import path from "node:path";

const port = Number(process.env.BOARDLOOP_PORT || "8741");

let starting: Promise<void> | null = null;

export function daemonPort(): number {
  return port;
}

export async function startDaemon(): Promise<void> {
  if (await canConnect()) {
    return;
  }
  if (!starting) {
    starting = ensure().finally(() => {
      starting = null;
    });
  }
  await starting;
  if (!(await canConnect())) {
    throw new Error("驾驶舱服务没有起来。本机需要 Python 3.10+。");
  }
}

async function ensure(): Promise<void> {
  if (await canConnect()) {
    return;
  }
  const root = process.env.BOARDLOOP_ROOT || path.join(process.cwd(), "firmware", "heartbeat");
  const child = spawn(/* turbopackIgnore: true */
    process.env.BOARDLOOP_PYTHON || "python3",
    ["-m", "boardloop", "serve", "--root", root, "--port", String(port)],
    {
      cwd: process.cwd(),
      env: { ...process.env, PYTHONPATH: process.cwd(), BOARDLOOP_ROOT: root },
      detached: true,
      stdio: "ignore",
    },
  );
  child.unref();
  for (let attempt = 0; attempt < 40; attempt += 1) {
    if (await canConnect()) {
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error("驾驶舱服务没有起来。本机需要 Python 3.10+。");
}

function canConnect(): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = net.connect(port, "127.0.0.1");
    const done = (ok: boolean) => {
      socket.removeAllListeners();
      socket.destroy();
      resolve(ok);
    };
    socket.once("connect", () => done(true));
    socket.once("error", () => done(false));
  });
}
