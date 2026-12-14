"use client";

import { useEffect, useState } from "react";
import { BoardForm } from "@/components/board-form";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { BoardState, MemoryRegion } from "@/lib/types";
import { Wave } from "@/components/wave";

const actions = [
  { id: "doctor", label: "体检" },
  { id: "build", label: "编译" },
  { id: "flash", label: "烧录" },
  { id: "serial", label: "串口" },
] as const;

const channels = [
  { id: "build", label: "编译" },
  { id: "flash", label: "烧录" },
  { id: "serial", label: "串口" },
  { id: "doctor", label: "体检" },
] as const;

const statusText: Record<string, string> = {
  idle: "待命",
  running: "进行中",
  ok: "通过",
  failed: "失败",
  skipped: "跳过",
  sim: "仿真",
  inconclusive: "未验证",
  cancelled: "已取消",
};

export function Cockpit() {
  const [state, setState] = useState<BoardState | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [choice, setChoice] = useState<{ runId: string; channel: string } | null>(null);

  useEffect(() => {
    let alive = true;
    let seen = -1;
    const apply = (next: BoardState) => {
      if (!alive || next.revision < seen) {
        return;
      }
      seen = next.revision;
      setState(next);
      setError("");
    };
    const pull = async () => {
      try {
        const response = await fetch("/api/state", { cache: "no-store" });
        const body = await readJson(response);
        if (!response.ok) {
          throw new Error(body.error || "驾驶舱暂时读不到状态");
        }
        apply(body as BoardState);
      } catch (caught) {
        if (alive) {
          setError(caught instanceof Error ? caught.message : "连不上驾驶舱");
        }
      }
    };
    void pull();
    const timer = window.setInterval(() => void pull(), 800);
    const source = new EventSource("/api/events");
    source.addEventListener("state", (event) => {
      try {
        apply(JSON.parse((event as MessageEvent).data) as BoardState);
      } catch {
        if (alive) {
          setError("驾驶舱服务没有起来。本机需要 Python 3.10+。");
        }
      }
    });
    return () => {
      alive = false;
      window.clearInterval(timer);
      source.close();
    };
  }, []);

  const runId = state?.run?.id ?? "";
  const followed = state?.run?.step && channels.some((item) => item.id === state.run?.step)
    ? state.run.step
    : "build";
  const channel = choice?.runId === runId ? choice.channel : followed;

  async function run(action: string) {
    setNotice("");
    const response = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, actor: "user" }),
    });
    const body = await readJson(response);
    if (!response.ok) {
      setNotice(body.error || "没有启动");
    }
  }

  const running = state?.run?.status === "running";
  const targetSim = state?.project.target === "sim";

  return (
    <main className="mx-auto flex min-h-full max-w-6xl flex-col gap-4 p-4 md:p-6">
      <header className="flex flex-col gap-3 border-b border-border pb-4 md:flex-row md:items-end md:justify-between">
        <div>
          <p className="text-xs tracking-[0.18em] text-primary">BOARDLOOP</p>
          <h1 className="mt-1 text-2xl font-semibold">{state?.project.name || "未命名工程"}</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {state?.project.chip || "芯片未知"}
            {state?.project.cpu ? ` · ${state.project.cpu}` : ""}
            {state ? ` · ${shortRoot(state.project.root)}` : ""}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={targetSim ? "secondary" : "default"}>{targetSim ? "仿真" : "实机"}</Badge>
          {state?.run ? (
            <Badge variant="outline">
              {actorLabel(state.run.actor)} · {statusText[state.run.status] || state.run.status}
            </Badge>
          ) : null}
        </div>
      </header>

      {!state && !error ? <p className="text-sm text-muted-foreground">正在连接驾驶舱…</p> : null}
      {targetSim ? (
        <p className="text-sm text-muted-foreground">
          编译用的是本机 arm-none-eabi-gcc。烧录不会写进芯片，串口文本来自主机上同一份代码。要接板子，在下面的菜单里选「接到板子上」。
        </p>
      ) : null}
      <BoardForm onSaved={(next) => { setState(next); setError(""); }} />
      {state?.configError ? <p className="text-sm text-destructive">{state.configError}</p> : null}
      {notice ? <p className="text-sm text-destructive">{notice}</p> : null}
      {error ? <p className="text-sm text-destructive">{error}</p> : null}

      <div className="flex flex-wrap gap-2">
        <Button onClick={() => void run("loop")} disabled={!state || running}>
          {running && state?.run?.action === "loop" ? "闭环进行中" : "闭环"}
        </Button>
        {actions.map((action) => (
          <Button
            key={action.id}
            variant="outline"
            onClick={() => void run(action.id)}
            disabled={!state || running}
          >
            {action.label}
          </Button>
        ))}
        <Button
          variant="destructive"
          onClick={() => void fetch("/api/cancel", { method: "POST" })}
          disabled={!state || !running}
        >
          取消
        </Button>
      </div>

      {state ? <div className="grid gap-4 lg:grid-cols-[220px_minmax(0,1fr)_300px]">
        <Card>
          <CardHeader>
            <CardTitle>阶梯</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {state.steps.map((step) => (
              <div key={step.id} className="border-l-2 border-border pl-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">{step.label}</span>
                  <span className={statusClass(step.status)}>{statusText[step.status] || step.status}</span>
                </div>
                <p className="mt-1 text-xs text-muted-foreground">
                  {step.ms != null ? `${step.ms} ms` : "—"}
                  {step.evidence ? ` · ${step.evidence}` : ""}
                </p>
              </div>
            ))}
          </CardContent>
        </Card>

        <Card className="min-w-0">
          <CardHeader>
            <CardTitle>日志</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {state.errors.length > 0 ? (
              <ul className="space-y-1 rounded-lg bg-destructive/10 p-3 text-sm text-destructive">
                {state.errors.slice(0, 8).map((item, index) => (
                  <li key={`${item.file}:${item.line}:${index}`}>
                    {item.file ? `${item.file}:${item.line} ` : ""}
                    {item.message}
                  </li>
                ))}
              </ul>
            ) : null}
            <Tabs
              value={channel}
              onValueChange={(value) => {
                if (typeof value === "string") {
                  setChoice({ runId, channel: value });
                }
              }}
            >
              <TabsList>
                {channels.map((item) => (
                  <TabsTrigger key={item.id} value={item.id}>
                    {item.label}
                  </TabsTrigger>
                ))}
              </TabsList>
              {channels.map((item) => (
                <TabsContent key={item.id} value={item.id}>
                  <ScrollArea className="h-72 rounded-lg bg-background/60">
                    <pre className="max-w-full p-3 font-mono text-xs leading-5 break-all whitespace-pre-wrap">
                      {state.logs[item.id]?.trim() || "这一路还没有输出。点「闭环」之后，编译器和串口的内容会留在这里。"}
                    </pre>
                  </ScrollArea>
                </TabsContent>
              ))}
            </Tabs>
          </CardContent>
        </Card>

        <div className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <CardTitle>占用</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              <Meter label="FLASH" region={state.memory?.flash ?? null} />
              <Meter label="RAM" region={state.memory?.ram ?? null} />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>串口</CardTitle>
              <p className="text-sm text-muted-foreground">
                给 Agent 的是分段拉流。这里只给你自己核对。
              </p>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              <p className="text-sm">
                <span className={statusClass(state.serial.verdict)}>
                  {state.serial.simulated ? "仿真串口 · " : ""}
                  {statusText[state.serial.verdict] || "待命"}
                </span>
                {state.serial.detail ? <span className="text-muted-foreground"> · {state.serial.detail}</span> : null}
              </p>
              <Wave points={state.serial.wave} />
              <ScrollArea className="h-28">
                <pre className="font-mono text-xs leading-5 text-muted-foreground">
                  {state.serial.lines.slice(-8).join("\n") || "还没有串口行。"}
                </pre>
              </ScrollArea>
            </CardContent>
          </Card>
        </div>
      </div> : null}

      {state && state.hints.length > 0 ? (
        <ul className="space-y-1 text-sm text-muted-foreground">
          {state.hints.map((hint) => (
            <li key={hint}>{hint}</li>
          ))}
        </ul>
      ) : null}
    </main>
  );
}

async function readJson(response: Response): Promise<{ error?: string }> {
  const text = await response.text();
  if (!text) {
    return {};
  }
  try {
    return JSON.parse(text) as { error?: string };
  } catch {
    const snippet = text.replace(/\s+/g, " ").slice(0, 80);
    if (snippet.startsWith("Internal S")) {
      throw new Error("驾驶舱服务没有起来。本机需要 Python 3.10+。");
    }
    throw new Error(snippet || "驾驶舱没有返回数据");
  }
}

function Meter({ label, region }: { label: string; region: MemoryRegion | null }) {
  const pct = region?.pct ?? 0;
  const width = Math.max(0, Math.min(100, pct));
  let caption = "还没编译";
  if (region?.used != null && region.size) {
    caption = `${region.used} B / ${region.size} B · ${region.pct}%`;
  } else if (region?.pct != null) {
    caption = `${region.pct}%`;
  } else if (region?.used != null) {
    caption = `${region.used} B`;
  }
  return (
    <div>
      <div className="mb-1 flex items-center justify-between text-sm">
        <span>{label}</span>
        <span className="text-muted-foreground">{caption}</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-muted">
        <div className="h-full bg-primary" style={{ width: `${width}%` }} />
      </div>
    </div>
  );
}

function shortRoot(root: string) {
  const marker = "firmware/";
  const index = root.lastIndexOf(marker);
  if (index >= 0) {
    return root.slice(index);
  }
  return root;
}

function actorLabel(actor: string) {
  if (actor === "agent") {
    return "Agent";
  }
  if (actor === "cli") {
    return "命令行";
  }
  return "面板";
}

function statusClass(status: string) {
  if (status === "ok") {
    return "text-primary";
  }
  if (status === "failed") {
    return "text-destructive";
  }
  if (status === "running") {
    return "text-primary";
  }
  if (status === "sim" || status === "inconclusive") {
    return "text-amber-300";
  }
  return "text-muted-foreground";
}
