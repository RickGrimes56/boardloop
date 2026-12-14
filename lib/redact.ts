/** Drop host filesystem locations from cockpit JSON before it leaves the server. */

const toolPath = /^(?:\/(?:usr|bin|opt|nix|home|Users|var|tmp|agent)\/\S+|[A-Za-z]:\\(?:[^\\\s"]+\\)*[^\\\s"]+)$/;

export function redactPayload(value: unknown): unknown {
  const root = findRoot(value);
  return walk(value, root);
}

function walk(value: unknown, root: string): unknown {
  if (typeof value === "string") {
    return scrub(value, root);
  }
  if (Array.isArray(value)) {
    return value.map((item) => walk(item, root));
  }
  if (!value || typeof value !== "object") {
    return value;
  }
  const source = value as Record<string, unknown>;
  const out: Record<string, unknown> = {};
  for (const [key, item] of Object.entries(source)) {
    if (key === "toolchain") {
      continue;
    }
    if (key === "root" && typeof item === "string") {
      out[key] = displayRoot(item);
      continue;
    }
    if (key === "path" && typeof item === "string") {
      out[key] = item && toolPath.test(item) ? "" : scrub(item, root);
      continue;
    }
    out[key] = walk(item, root);
  }
  return out;
}

function findRoot(value: unknown): string {
  if (!value || typeof value !== "object") {
    return "";
  }
  const record = value as Record<string, unknown>;
  if (typeof record.root === "string" && record.root.includes("/")) {
    return record.root;
  }
  const project = record.project;
  if (project && typeof project === "object" && typeof (project as { root?: unknown }).root === "string") {
    return (project as { root: string }).root;
  }
  const state = record.state;
  if (state && typeof state === "object") {
    return findRoot(state);
  }
  return "";
}

function displayRoot(root: string): string {
  const marker = "firmware/";
  const index = root.lastIndexOf(marker);
  if (index >= 0) {
    return root.slice(index).replaceAll("\\", "/");
  }
  const parts = root.split(/[/\\]/).filter(Boolean);
  return parts[parts.length - 1] || "工程";
}

function scrub(text: string, root: string): string {
  let out = text;
  if (root.length > 1) {
    out = out.split(root).join(displayRoot(root));
    const windows = root.replaceAll("/", "\\");
    if (windows !== root) {
      out = out.split(windows).join(displayRoot(root));
    }
  }
  out = out.replace(/[A-Za-z]:\\(?:[^\\\s"]+\\)*[^\\\s"]+/g, (match) => match.split("\\").pop() || "文件");
  out = out.replace(/(?:^|[\s:])\/(?:[\w.+@-]+\/)+[\w.+@-]+/g, (match) => {
    const lead = match.startsWith("/") ? "" : match[0];
    const path = lead ? match.slice(1) : match;
    if (path.startsWith("/usr/") || path.startsWith("/bin/") || path.startsWith("/opt/") || path.startsWith("/nix/")) {
      return `${lead}已安装`;
    }
    return `${lead}${path.split("/").pop() || "文件"}`;
  });
  return out;
}
