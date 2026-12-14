import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

const steps = [
  {
    title: "放到本机插件目录",
    body: "Windows 放到 %USERPROFILE%\\.cursor\\plugins\\local\\boardloop。macOS 和 Linux 放到 ~/.cursor/plugins/local/boardloop。目录名就是 boardloop，里面要能看到 .cursor-plugin/plugin.json。",
  },
  {
    title: "在 Cursor 里打开",
    body: "完全退出 Cursor 再打开。Customize → MCPs 里打开 boardloop。Windows 上如果起不来，把插件目录里 mcp.json 的 command 改成 py，args 改成 [\"-3\", \"${CURSOR_PLUGIN_ROOT}/boardloop/mcp_entry.py\"]。",
  },
  {
    title: "对本机环境说一句话",
    body: "打开你的 Cortex-M 工程，直接说：扫一下工程，编译，用 OpenOCD 烧录，再盯着 COM 口。芯片、下载器、波特率和端口用白话说就行。",
  },
];

export default function Home() {
  return (
    <main className="mx-auto flex min-h-full max-w-3xl flex-col gap-6 p-4 md:p-8">
      <header className="flex flex-col gap-3 border-b border-border pb-6">
        <p className="text-xs tracking-[0.18em] text-primary">BOARDLOOP</p>
        <h1 className="text-2xl font-semibold md:text-3xl">Cursor 里的 Cortex-M 插件</h1>
        <p className="text-sm text-muted-foreground md:text-base">
          编译、OpenOCD 烧录、调试和 COM 口日志都在你自己的电脑上完成。Agent 直接拿到结果，不用把日志贴回来。
        </p>
        <div className="flex flex-wrap gap-2">
          <Badge>本机插件</Badge>
          <Badge variant="secondary">STM32 / GD32 / Cortex-M</Badge>
        </div>
      </header>

      <section className="grid gap-3">
        {steps.map((step, index) => (
          <Card key={step.title}>
            <CardHeader>
              <CardTitle>
                {index + 1}. {step.title}
              </CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-sm text-muted-foreground wrap-anywhere">{step.body}</p>
            </CardContent>
          </Card>
        ))}
      </section>

      <Card>
        <CardHeader>
          <CardTitle>厂家脚本</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-2 text-sm text-muted-foreground wrap-anywhere">
          <p>GD32、AT32、MM32 这一类，把厂家的 OpenOCD .cfg 和 .svd 放进工程目录。Agent 扫到之后会用来烧录和调试。</p>
          <p>ST 多数可以先用 OpenOCD 自带的 target/stm32f1x.cfg 这类脚本。没有 .svd 也能下断点，只是外设寄存器没有名字。</p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>本机要有</CardTitle>
        </CardHeader>
        <CardContent>
          <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground wrap-anywhere">
            <li>Python 3.10 或更新</li>
            <li>arm-none-eabi-gcc</li>
            <li>OpenOCD 或 st-flash</li>
            <li>Windows 看串口时：pip install pyserial</li>
          </ul>
        </CardContent>
      </Card>
    </main>
  );
}
