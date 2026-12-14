import type { BoardOptions } from "@/lib/types";

/** Shown when the cockpit service is down, so the menus are still there. */
export const fallbackOptions: BoardOptions = {
  chips: [
    { value: "STM32F103C8", label: "STM32F103C8（蓝丸）", cpu: "cortex-m3", needsVendor: false },
    { value: "STM32F407VG", label: "STM32F407VG", cpu: "cortex-m4", needsVendor: false },
    { value: "STM32F411CE", label: "STM32F411CE", cpu: "cortex-m4", needsVendor: false },
    { value: "GD32F303CC", label: "GD32F303CC", cpu: "cortex-m4", needsVendor: true },
    { value: "nRF52840", label: "nRF52840", cpu: "cortex-m4", needsVendor: false },
  ],
  modes: [
    { value: "hardware", label: "接到板子上" },
    { value: "sim", label: "只在电脑上仿真" },
  ],
  builds: [
    { value: "auto", label: "自动看工程" },
    { value: "cmake", label: "CMake" },
    { value: "make", label: "Makefile" },
    { value: "pio", label: "PlatformIO" },
    { value: "gcc", label: "沿用工程里的源文件" },
  ],
  interfaces: [
    { value: "stlink", label: "ST-Link" },
    { value: "cmsis-dap", label: "CMSIS-DAP" },
    { value: "jlink", label: "J-Link" },
  ],
  bauds: [9600, 115200, 230400, 460800, 921600],
  expects: [
    { value: "alive", label: "看到 [alive]" },
    { value: "ready", label: "看到 ready" },
    { value: "ok", label: "看到 OK" },
    { value: "boot", label: "看到 boot" },
  ],
  ports: ["auto"],
  vendorCfgs: [],
  svds: [],
  current: {
    chip: "STM32F103C8",
    target: "sim",
    build: "gcc",
    interface: "stlink",
    port: "auto",
    baud: 115200,
    expect: "alive",
    vendorCfg: "",
    svd: "",
  },
};
