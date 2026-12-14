export type MenuChoice = {
  value: string;
  label: string;
  cpu?: string;
  needsVendor?: boolean;
};

export type BoardDraft = {
  chip: string;
  target: string;
  build: string;
  interface: string;
  port: string;
  baud: number;
  expect: string;
  vendorCfg: string;
  svd: string;
};

export type BoardOptions = {
  chips: MenuChoice[];
  modes: MenuChoice[];
  builds: MenuChoice[];
  interfaces: MenuChoice[];
  bauds: number[];
  expects: MenuChoice[];
  ports: string[];
  vendorCfgs: string[];
  svds: string[];
  current: BoardDraft;
};

export type MemoryRegion = {
  used: number | null;
  size: number | null;
  pct: number | null;
};

export type BoardState = {
  revision: number;
  root: string;
  project: {
    name: string;
    chip: string;
    cpu: string;
    target: string;
    backend: string;
    discovered: boolean;
    root: string;
  };
  configError: string;
  hints: string[];
  ports: string[];
  run: {
    id: string;
    action: string;
    status: string;
    step: string;
    actor: string;
  } | null;
  steps: Array<{
    id: string;
    label: string;
    status: string;
    ms: number | null;
    evidence: string;
  }>;
  memory: { flash: MemoryRegion | null; ram: MemoryRegion | null } | null;
  logs: Record<string, string>;
  errors: Array<{
    file: string;
    line: number;
    column: number;
    level: string;
    message: string;
  }>;
  warnings: Array<{ file: string; line: number; message: string }>;
  serial: {
    verdict: string;
    simulated: boolean;
    detail: string;
    lines: string[];
    wave: Array<{ sine: number; tri: number; sq: number }>;
  };
};
