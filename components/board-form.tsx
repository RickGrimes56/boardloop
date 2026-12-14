"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { fallbackOptions } from "@/lib/catalog";
import type { BoardDraft, BoardOptions, BoardState, MenuChoice } from "@/lib/types";

export function BoardForm({ onSaved }: { onSaved: (state: BoardState) => void }) {
  const [options, setOptions] = useState<BoardOptions>(fallbackOptions);
  const [draft, setDraft] = useState<BoardDraft>(fallbackOptions.current);
  const [ready, setReady] = useState(false);
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);

  async function load(keepNotice = false) {
    try {
      const response = await fetch("/api/options", { cache: "no-store" });
      const body = (await readBody(response)) as BoardOptions & { error?: string };
      if (!response.ok || !body.chips) {
        throw new Error(body.error || "菜单还读不到工程");
      }
      setOptions(body);
      setDraft(body.current);
      setReady(true);
      if (!keepNotice) {
        setNotice("");
      }
    } catch (caught) {
      setNotice(caught instanceof Error ? caught.message : "菜单还读不到工程");
    }
  }

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, []);

  const chip = options.chips.find((item) => item.value === draft.chip);
  const vendorItems = [{ value: "none", label: "用芯片对应的 OpenOCD 脚本" }, ...options.vendorCfgs.map(fileChoice)];
  const svdItems = [{ value: "none", label: "先不看外设名" }, ...options.svds.map(fileChoice)];

  async function save() {
    setSaving(true);
    setNotice("");
    try {
      const response = await fetch("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(draft),
      });
      const body = await readBody(response);
      if (!response.ok) {
        throw new Error(body.error || "没有保存");
      }
      if (body.state) {
        onSaved(body.state as BoardState);
      }
      setNotice("演示已按这些选项更新。");
      await load(true);
    } catch (caught) {
      setNotice(caught instanceof Error ? caught.message : "没有保存");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card>
      <CardHeader className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <CardTitle>这块板</CardTitle>
          <p className="text-sm text-muted-foreground">点菜单选择。不用写配置文件。</p>
        </div>
        <Button variant="outline" onClick={() => void load()} disabled={saving}>
          刷新菜单
        </Button>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Menu label="芯片" value={draft.chip} items={options.chips} onChange={(chip) => setDraft({ ...draft, chip })} />
          <Menu label="怎么用" value={draft.target} items={options.modes} onChange={(target) => setDraft({ ...draft, target })} />
          <Menu label="怎么编译" value={draft.build} items={options.builds} onChange={(build) => setDraft({ ...draft, build })} />
          <Menu
            label="下载器"
            value={draft.interface}
            items={options.interfaces}
            onChange={(iface) => setDraft({ ...draft, interface: iface })}
          />
          <Menu
            label="串口"
            value={draft.port}
            items={options.ports.map((port) => ({ value: port, label: port === "auto" ? "自动找串口" : port }))}
            onChange={(port) => setDraft({ ...draft, port })}
          />
          <Menu
            label="波特率"
            value={String(draft.baud)}
            items={options.bauds.map((baud) => ({ value: String(baud), label: String(baud) }))}
            onChange={(baud) => setDraft({ ...draft, baud: Number(baud) })}
          />
          <Menu label="串口里要看到" value={draft.expect} items={options.expects} onChange={(expect) => setDraft({ ...draft, expect })} />
          <Menu
            label="厂家 OpenOCD 脚本"
            value={draft.vendorCfg || "none"}
            items={vendorItems}
            onChange={(vendorCfg) => setDraft({ ...draft, vendorCfg: vendorCfg === "none" ? "" : vendorCfg })}
          />
          <Menu
            label="厂家 SVD"
            value={draft.svd || "none"}
            items={svdItems}
            onChange={(svd) => setDraft({ ...draft, svd: svd === "none" ? "" : svd })}
          />
        </div>
        {chip?.needsVendor && !draft.vendorCfg ? (
          <p className="text-sm text-muted-foreground">
            {chip.label} 的烧录和调试通常要用厂家的 .cfg。放进你自己的工程后，由本机插件使用。这个公开页面读不到你电脑上的文件。
          </p>
        ) : null}
        {chip?.cpu ? <p className="text-sm text-muted-foreground">内核 {chip.cpu}</p> : null}
        <div className="flex flex-wrap items-center gap-3">
          <Button onClick={() => void save()} disabled={saving || !ready}>
            {saving ? "正在保存" : "用这些选项"}
          </Button>
          {notice ? <p className="text-sm text-muted-foreground">{notice}</p> : null}
        </div>
      </CardContent>
    </Card>
  );
}

function Menu({
  label,
  value,
  items,
  onChange,
}: {
  label: string;
  value: string;
  items: MenuChoice[];
  onChange: (value: string) => void;
}) {
  const safe = items.some((item) => item.value === value) ? value : items[0]?.value;
  return (
    <label className="flex min-w-0 flex-col gap-1 text-xs text-muted-foreground">
      {label}
      <Select
        value={safe}
        onValueChange={(next) => {
          if (next) {
            onChange(next);
          }
        }}
      >
        <SelectTrigger className="w-full">
          <SelectValue>
            {(value: string) => items.find((item) => item.value === value)?.label ?? value}
          </SelectValue>
        </SelectTrigger>
        <SelectContent>
          {items.map((item) => (
            <SelectItem key={item.value} value={item.value}>
              {item.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </label>
  );
}

function fileChoice(path: string): MenuChoice {
  const name = path.split("/").pop() || path;
  return { value: path, label: name };
}

async function readBody(response: Response): Promise<{ error?: string; state?: BoardState; chips?: unknown }> {
  const text = await response.text();
  if (!text) {
    return {};
  }
  try {
    return JSON.parse(text) as { error?: string; state?: BoardState; chips?: unknown };
  } catch {
    const snippet = text.replace(/\s+/g, " ").slice(0, 80);
    if (snippet.startsWith("Internal S")) {
      throw new Error("驾驶舱服务没有起来。本机需要 Python 3.10+。");
    }
    throw new Error(snippet || "驾驶舱没有返回数据");
  }
}
