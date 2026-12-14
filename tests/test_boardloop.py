"""Parser, build, serial, HTTP, and MCP coverage for the firmware loop."""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "firmware" / "heartbeat"
sys.path.insert(0, str(ROOT))

from boardloop.config import ConfigError, load_config  # noqa: E402
from boardloop.engine import Engine  # noqa: E402
from boardloop.parsers import parse_diagnostics, parse_memory_usage, settle_elab  # noqa: E402
from boardloop.server import _make_handler, pid_path  # noqa: E402


class ParserTests(unittest.TestCase):
    def test_gcc_diagnostics(self) -> None:
        text = "\n".join([
            "src/main.c:42:5: error: 'foo' undeclared (first use in this function)",
            "src/main.c:42:5: note: each undeclared identifier is reported only once",
            "src/heartbeat.c:10:9: warning: unused variable 'n' [-Wunused-variable]",
            "arm-none-eabi-ld: src/main.c:88: undefined reference to `Missing_Init'",
        ])
        errors, warnings = parse_diagnostics(text)
        self.assertEqual(errors[0]["file"], "src/main.c")
        self.assertEqual(errors[0]["line"], 42)
        self.assertEqual(errors[1]["line"], 88)
        self.assertEqual(len(warnings), 1)
        self.assertEqual(len(errors), 2)

    def test_memory_usage_line(self) -> None:
        text = """
Memory region         Used Size  Region Size  %age Used
           FLASH:         372 B        64 KB      0.57%
             RAM:           4 B        20 KB      0.02%
"""
        memory = parse_memory_usage(text)
        assert memory is not None
        self.assertEqual(memory["flash"]["used"], 372)
        self.assertEqual(memory["flash"]["size"], 65536)
        self.assertAlmostEqual(memory["ram"]["pct"], 0.02)

    def test_elab_summary(self) -> None:
        text = "RAM 16.29% · FLASH 9.39%\nVerified OK\n[alive] tick=1\n"
        settled = settle_elab(text, 0)
        self.assertTrue(settled["verified"])
        self.assertTrue(settled["alive"])
        self.assertAlmostEqual(settled["memory"]["flash"]["pct"], 9.39)


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.project = self.tmp / "heartbeat"
        shutil.copytree(SAMPLE, self.project, ignore=shutil.ignore_patterns("build"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp)

    def test_rejects_path_escape_and_injected_flags(self) -> None:
        raw = json.loads((self.project / "boardloop.json").read_text(encoding="utf-8"))
        raw["build"]["sources"] = ["../secrets.c"]
        (self.project / "boardloop.json").write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(self.project)

        raw = json.loads((SAMPLE / "boardloop.json").read_text(encoding="utf-8"))
        raw["build"]["cflags"] = ["-I/tmp"]
        (self.project / "boardloop.json").write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(self.project)


class EngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.project = self.tmp / "heartbeat"
        shutil.copytree(SAMPLE, self.project, ignore=shutil.ignore_patterns("build"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sim_loop_reports_memory_and_serial(self) -> None:
        engine = Engine(self.project)
        state = engine.wait(engine.start("loop", "cli"), timeout=90)
        self.assertEqual(state["run"]["status"], "ok", format_failure(state))
        self.assertEqual(state["steps"][1]["status"], "ok")
        self.assertEqual(state["steps"][2]["status"], "sim")
        self.assertGreater(state["memory"]["flash"]["used"], 0)
        self.assertGreater(state["memory"]["ram"]["used"], 0)
        self.assertEqual(state["serial"]["verdict"], "ok")
        self.assertTrue(state["serial"]["simulated"])
        self.assertGreaterEqual(len(state["serial"]["wave"]), 8)
        self.assertEqual(state["errors"], [])
        self.assertNotIn("warning:", state["logs"]["build"])
        self.assertIn("[alive] tick=1", state["logs"]["serial"])
        self.assertIn("[alive] tick=1", state["serial"]["detail"])
        self.assertNotIn("\\", state["serial"]["detail"])
        again = engine.wait(engine.start("build", "cli"), timeout=60)
        self.assertEqual(again["run"]["status"], "ok", format_failure(again))
        self.assertEqual(again["serial"]["verdict"], "ok")
        self.assertEqual(again["steps"][2]["status"], "sim")
        self.assertEqual(again["steps"][3]["status"], "ok")
        self.assertGreater(again["memory"]["flash"]["used"], 0)

    def test_build_failure_is_structured(self) -> None:
        path = self.project / "src" / "main.c"
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "Heartbeat_Init();",
                "Heartbeat_Init();\n        missing_symbol();",
            ),
            encoding="utf-8",
        )
        engine = Engine(self.project)
        state = engine.wait(engine.start("build", "cli"), timeout=60)
        self.assertEqual(state["run"]["status"], "failed", format_failure(state))
        self.assertTrue(any("missing_symbol" in item["message"] for item in state["errors"]))
        self.assertTrue(any(item["file"].endswith("src/main.c") for item in state["errors"]))

    def test_cancel_stops_a_running_command(self) -> None:
        engine = Engine(self.project)
        holder: dict = {}

        def work() -> None:
            holder["result"] = engine.run_argv(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                engine.root,
                20,
                "build",
            )

        thread = threading.Thread(target=work)
        thread.start()
        time.sleep(0.4)
        engine.request_cancel()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(holder["result"].cancelled)

    def test_hardware_serial_reads_a_pty(self) -> None:
        import pty

        master, slave = pty.openpty()
        try:
            name = os.ttyname(slave)
            raw = json.loads((self.project / "boardloop.json").read_text(encoding="utf-8"))
            raw["target"] = "hardware"
            raw["serial"]["port"] = name
            raw["serial"]["timeoutSec"] = 3
            (self.project / "boardloop.json").write_text(json.dumps(raw), encoding="utf-8")

            def write() -> None:
                time.sleep(0.3)
                os.write(master, b"boot\n[alive] tick=4\nwave,1,-2,3\n")

            threading.Thread(target=write, daemon=True).start()
            engine = Engine(self.project)
            state = engine.wait(engine.start("serial", "cli"), timeout=10)
            self.assertEqual(state["serial"]["verdict"], "ok", format_failure(state))
            self.assertFalse(state["serial"]["simulated"])
            self.assertEqual(state["serial"]["wave"][0]["sq"], 3)
        finally:
            os.close(master)
            os.close(slave)


class HttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.project = self.tmp / "heartbeat"
        shutil.copytree(SAMPLE, self.project, ignore=shutil.ignore_patterns("build"))
        self.engine = Engine(self.project)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.engine))
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_address[1]

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(3)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cross_site_write_is_rejected(self) -> None:
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/run",
            data=b'{"action":"doctor"}',
            method="POST",
            headers={"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(caught.exception.code, 403)

    def test_second_run_is_busy(self) -> None:
        import pty

        master, slave = pty.openpty()
        try:
            raw = json.loads((self.project / "boardloop.json").read_text(encoding="utf-8"))
            raw["target"] = "hardware"
            raw["serial"]["port"] = os.ttyname(slave)
            raw["serial"]["timeoutSec"] = 4
            (self.project / "boardloop.json").write_text(json.dumps(raw), encoding="utf-8")
            status, _payload = post(self.port, "/api/run", {"action": "serial", "actor": "user"})
            self.assertEqual(status, 202)
            time.sleep(0.2)
            status, payload = post(self.port, "/api/run", {"action": "doctor"})
            self.assertEqual(status, 409)
            self.assertIn("已有任务", payload["error"])
        finally:
            os.close(master)
            os.close(slave)


class McpTests(unittest.TestCase):
    def test_agent_loop_returns_the_log(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        project = tmp / "heartbeat"
        shutil.copytree(SAMPLE, project, ignore=shutil.ignore_patterns("build"))
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        env = os.environ.copy()
        env["BOARDLOOP_PORT"] = str(port)
        env["BOARDLOOP_ROOT"] = str(project)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "boardloop" / "mcp_entry.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=str(ROOT),
        )
        assert proc.stdin is not None
        assert proc.stdout is not None
        try:
            send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            init = read_message(proc.stdout)
            self.assertEqual(init["result"]["serverInfo"]["name"], "boardloop")
            send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            listed = read_message(proc.stdout)
            names = [item["name"] for item in listed["result"]["tools"]]
            self.assertIn("board_loop", names)
            self.assertIn("board_serial_read", names)
            self.assertIn("board_debug_start", names)
            send(proc, {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "board_loop", "arguments": {}},
            })
            called = read_message(proc.stdout)
            text = called["result"]["content"][0]["text"]
            self.assertIn("结论: 通过", text)
            self.assertIn("仿真", text)
            self.assertIn("FLASH", text)
            self.assertNotIn("missing_symbol", text)
        finally:
            proc.kill()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            path = pid_path(port)
            if path.is_file():
                try:
                    os.kill(int(path.read_text(encoding="utf-8").strip()), signal.SIGTERM)
                except (ProcessLookupError, ValueError):
                    pass
            shutil.rmtree(tmp, ignore_errors=True)


class StreamTests(unittest.TestCase):
    def test_only_four_live_streams(self) -> None:
        from boardloop.engine import TooManyStreams

        engine = Engine(SAMPLE)
        held = [engine.subscribe() for _ in range(4)]
        with self.assertRaises(TooManyStreams):
            engine.subscribe()
        engine.unsubscribe(held.pop())
        extra = engine.subscribe()
        for item in [*held, extra]:
            engine.unsubscribe(item)


class ChoiceTests(unittest.TestCase):
    def test_menu_save_keeps_sources_and_rejects_a_stray_path(self) -> None:
        from boardloop.choices import apply_form, form_options

        root = Path(tempfile.mkdtemp())
        project = root / "heartbeat"
        shutil.copytree(SAMPLE, project, ignore=shutil.ignore_patterns("build"))
        try:
            options = form_options(project, load_config(project), [])
            values = {item["value"] for item in options["chips"]}
            self.assertIn("STM32F103C8", values)
            self.assertIn("GD32F303CC", values)
            apply_form(project, {
                "chip": "STM32F407VG",
                "target": "hardware",
                "build": "gcc",
                "interface": "cmsis-dap",
                "port": "COM10",
                "baud": 115200,
                "expect": "alive",
                "vendorCfg": "",
                "svd": "",
            })
            saved = json.loads((project / "boardloop.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["chip"], "STM32F407VG")
            self.assertEqual(saved["target"], "hardware")
            self.assertEqual(saved["serial"]["port"], "COM10")
            self.assertEqual(saved["flash"]["interface"], "cmsis-dap")
            self.assertIn("startup.s", saved["build"]["sources"])
            with self.assertRaises(ConfigError):
                apply_form(project, {**saved, "chip": "not-a-chip", "vendorCfg": "../secret.cfg"})
        finally:
            shutil.rmtree(root, ignore_errors=True)


class CortexTests(unittest.TestCase):
    def test_chip_families(self) -> None:
        from boardloop.chips import lookup_chip

        f103 = lookup_chip("STM32F103C8T6")
        assert f103 is not None
        self.assertEqual(f103.cpu, "cortex-m3")
        self.assertEqual(f103.openocd, "stm32f1x")
        self.assertFalse(f103.needs_vendor)
        f407 = lookup_chip("STM32F407VG")
        assert f407 is not None
        self.assertEqual(f407.cpu, "cortex-m4")
        gd32 = lookup_chip("GD32F303CC")
        assert gd32 is not None
        self.assertTrue(gd32.needs_vendor)
        nrf = lookup_chip("nRF52840")
        assert nrf is not None
        self.assertEqual(nrf.openocd, "nrf52")

    def test_scan_keeps_cortex_and_skips_other_cpus(self) -> None:
        from boardloop.scan import scan_workspace

        root = Path(tempfile.mkdtemp())
        try:
            app = root / "app"
            app.mkdir()
            (app / "CMakeLists.txt").write_text(
                "STM32F407VG\narm-none-eabi-gcc -mcpu=cortex-m4\n",
                encoding="utf-8",
            )
            noise = root / "node_modules" / "lib"
            noise.mkdir(parents=True)
            (noise / "CMakeLists.txt").write_text("arm-none-eabi-gcc -mcpu=cortex-m3\n", encoding="utf-8")
            rv = root / "rv"
            rv.mkdir()
            (rv / "Makefile").write_text("riscv64-unknown-elf-gcc\n", encoding="utf-8")
            hits = scan_workspace([root])
            names = [item["name"] for item in hits]
            self.assertEqual(names, ["app"])
            self.assertEqual(hits[0]["cpu"], "cortex-m4")
            self.assertEqual(hits[0]["chip"], "STM32F407VG")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_vendor_cfg_path_and_openocd_argv(self) -> None:
        from boardloop.debug import check_gdb_command, load_svd, openocd_argv

        raw = json.loads((SAMPLE / "boardloop.json").read_text(encoding="utf-8"))
        raw["debug"] = {"vendorCfg": "../evil.cfg"}
        project = Path(tempfile.mkdtemp()) / "fw"
        project.mkdir()
        (project / "boardloop.json").write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(project)
        raw["debug"] = {"vendorCfg": "openocd/chip.cfg"}
        (project / "boardloop.json").write_text(json.dumps(raw), encoding="utf-8")
        loaded = load_config(project)
        self.assertEqual(loaded.debug["vendorCfg"], "openocd/chip.cfg")

        vendor = project / "openocd" / "chip.cfg"
        vendor.parent.mkdir()
        vendor.write_text("set _CHIPNAME gd32\n", encoding="utf-8")
        argv = openocd_argv("/usr/bin/openocd", "stlink", "stm32f1x", "openocd/chip.cfg", project, ["gdb_port 3333"])
        files = [argv[index + 1] for index, item in enumerate(argv) if item == "-f"]
        self.assertIn("interface/stlink.cfg", files)
        self.assertIn(str(vendor), files)

        vendor.write_text("source [find interface/cmsis-dap.cfg]\n", encoding="utf-8")
        argv = openocd_argv("/usr/bin/openocd", "stlink", "stm32f1x", "openocd/chip.cfg", project, [])
        files = [argv[index + 1] for index, item in enumerate(argv) if item == "-f"]
        self.assertEqual(files, [str(vendor)])

        self.assertEqual(check_gdb_command("info registers"), "info registers")
        self.assertEqual(check_gdb_command("monitor reset halt"), "monitor reset halt")
        with self.assertRaises(ConfigError):
            check_gdb_command("shell ls")
        with self.assertRaises(ConfigError):
            check_gdb_command("python print(1)")

        svd = project / "chip.svd"
        svd.write_text(
            "<peripheral><name>GPIOA</name><baseAddress>0x40010800</baseAddress>"
            "<description>gpio</description><registers><register><name>CRL</name>"
            "<addressOffset>0x00</addressOffset><description>control</description></register></registers></peripheral>",
            encoding="utf-8",
        )
        parsed = load_svd(svd)
        self.assertEqual(parsed[0]["name"], "GPIOA")
        self.assertEqual(parsed[0]["registers"][0]["name"], "CRL")
        shutil.rmtree(project.parent, ignore_errors=True)

    def test_serial_follow_returns_only_new_lines(self) -> None:
        import pty

        from boardloop.follow import SerialFollow

        master, slave = pty.openpty()
        follow = SerialFollow()
        try:
            follow.start(os.ttyname(slave), 115200)
            os.write(master, b"boot\n[alive] tick=1\n")
            first = follow.read(0, 1000, 40)
            self.assertEqual(first["lines"], ["boot", "[alive] tick=1"])
            os.write(master, b"[alive] tick=2\n")
            second = follow.read(first["cursor"], 1000, 40)
            self.assertEqual(second["lines"], ["[alive] tick=2"])
            third = follow.read(None, 200, 40)
            self.assertEqual(third["lines"], [])
        finally:
            follow.close()
            os.close(master)
            os.close(slave)


def post(port: int, path: str, body: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def send(proc: subprocess.Popen, message: dict) -> None:
    assert proc.stdin is not None
    proc.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
    proc.stdin.flush()


def read_message(stream) -> dict:
    line = stream.readline()
    if not line:
        raise AssertionError("MCP 没有返回")
    if line.lstrip().startswith(b"{"):
        return json.loads(line.decode("utf-8"))
    headers = {}
    while line not in (b"\r\n", b"\n"):
        key, value = line.split(b":", 1)
        headers[key.decode().lower().strip()] = value.decode().strip()
        line = stream.readline()
    length = int(headers["content-length"])
    return json.loads(stream.read(length).decode("utf-8"))


def format_failure(state: dict) -> str:
    return json.dumps(
        {
            "run": state.get("run"),
            "steps": state.get("steps"),
            "errors": state.get("errors"),
            "logs": state.get("logs"),
        },
        ensure_ascii=False,
    )[:4000]


if __name__ == "__main__":
    unittest.main()
