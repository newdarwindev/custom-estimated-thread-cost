"""Record two Codex turns using local Responses and Langfuse fixtures."""

import argparse
import json
import os
import shlex
import shutil
import ssl
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
TURNS = (
    ("Summarize the first task.", "The first task is complete.", 0.0124),
    ("What happened in the second task?", "The second task is complete.", 0.0382),
)
FOOTERS = ("💰 $0.012 / $0.012", "💰 $0.051 / $0.038")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_body(self, content_type, body):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, value):
        self.send_body("application/json", json.dumps(value).encode())


def responses_handler():
    requests = count()

    class Responses(Handler):
        def do_GET(self):
            if self.path == "/v1/models":
                self.send_json({"object": "list", "data": []})
            else:
                self.send_error(404)

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.path != "/v1/responses":
                self.send_error(404)
                return
            request = json.loads(body)
            user_inputs = [
                block.get("text")
                for item in request.get("input", [])
                if item.get("role") == "user"
                for block in item.get("content", [])
            ]
            replies = {prompt: reply for prompt, reply, _ in TURNS}
            reply = (
                replies.get(user_inputs[-1], "Mocked two-turn test")
                if user_inputs
                else "Mocked two-turn test"
            )
            index = next(requests)
            response = {"id": f"resp_{index}"}
            item = {
                "id": f"msg_{index}",
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": reply}],
            }
            events = [
                {"type": "response.created", "response": response},
                {"type": "response.output_item.done", "item": item},
                {
                    "type": "response.completed",
                    "response": {
                        **response,
                        "usage": {
                            "input_tokens": 1800,
                            "output_tokens": 12,
                            "total_tokens": 1812,
                        },
                    },
                },
            ]
            body = "".join(
                f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
                for event in events
            )
            self.send_body("text/event-stream", body.encode())

    return Responses


def langfuse_handler(observations):
    class Langfuse(Handler):
        def do_GET(self):
            request = urlsplit(self.path)
            if request.path != "/api/public/v2/observations":
                self.send_error(404)
                return
            filters = json.loads(parse_qs(request.query)["filter"][0])
            match = filters[0]
            rows = [
                row
                for row in observations
                if row.get(match["column"]) == match["value"]
            ]
            self.send_json({"data": rows, "meta": {}})

    return Langfuse


@contextmanager
def serve(handler, tls=None):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        if tls:
            server.socket = tls.wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


def record(root, output, codex):
    workspace = root / "workspace"
    workspace.mkdir()

    def git(*args):
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.com",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            cwd=workspace,
            check=True,
            capture_output=True,
        )

    git("init", "-qb", "main")
    fixture = workspace / "fixture.txt"
    fixture.write_text("keep\nremove\n")
    git("add", ".")
    git("commit", "-qm", "Base")
    git("switch", "-qc", "feature")
    fixture.write_text("keep\nfirst\nsecond\n")
    git("add", ".")
    git("commit", "-qm", "Branch changes")
    codex_home = root / ".codex"
    codex_home.mkdir()
    cert, key = root / "cert.pem", root / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    observations = []
    with (
        serve(responses_handler()) as openai,
        serve(langfuse_handler(observations), tls) as langfuse,
    ):
        (root / "langfuse.json").write_text(
            json.dumps(
                {
                    "base_url": f"https://127.0.0.1:{langfuse}",
                    "public_key": "fixture",
                    "secret_key": "fixture",
                    "ca_file": str(cert),
                }
            )
        )
        (codex_home / "config.toml").write_text(
            f"""model = "gpt-5.4"
model_provider = "fixture"
approval_policy = "never"
sandbox_mode = "read-only"
check_for_update_on_startup = false
[model_providers.fixture]
name = "Mock OpenAI"
base_url = "http://127.0.0.1:{openai}/v1"
wire_api = "responses"
request_max_retries = 0
stream_max_retries = 0
[projects.{json.dumps(str(workspace))}]
trust_level = "trusted"
[features]
tui_extensions_statusline = true
[mcp_servers.custom-estimated-thread-cost]
command = {json.dumps(sys.executable)}
args = [{json.dumps(str(ROOT / "run.py"))}]
[mcp_servers.custom-estimated-thread-cost.env]
HOME = {json.dumps(str(root))}
CODEX_HOME = {json.dumps(str(codex_home))}
CODEX_THREAD_COST_CONFIG = {json.dumps(str(root / "langfuse.json"))}
[tui]
screen_reader_detection_done = true
show_tooltips = false
status_line = ["model-with-reasoning", "current-dir", "branch-changes", "model", "permissions", "approval-mode", "used-tokens", "estimated-thread-cost"]
status_line_provider = {{ server = "custom-estimated-thread-cost", tool = "statusline" }}
"""
        )
        drive_tmux(root, workspace, output, codex, observations)


def drive_tmux(root, workspace, output, codex, observations):
    width, height = 90, 22
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(root),
        "CODEX_HOME": str(root / ".codex"),
        "CODEX_THREAD_COST_CONFIG": str(root / "langfuse.json"),
        "LANG": "C.UTF-8",
        "TERM": "xterm-256color",
    }

    def tmux(*args, check=True):
        return subprocess.run(
            ["tmux", "-S", str(root / "tmux.sock"), "-f", "/dev/null", *args],
            env=env,
            check=check,
            text=True,
            capture_output=True,
        ).stdout

    start = time.monotonic()
    frames = []
    previous = ""

    def capture():
        nonlocal previous
        screen = tmux("capture-pane", "-p", "-e", "-t", "recording")
        if previous != screen:
            lines = "\x1b[0m\r\n".join(screen.rstrip("\n").split("\n"))
            frames.append(
                [
                    round(time.monotonic() - start, 3),
                    "o",
                    "\x1b[0m\x1b[2J\x1b[H" + lines,
                ]
            )
            previous = screen
        return screen

    def wait_for(text):
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            screen = capture()
            plain = tmux("capture-pane", "-p", "-t", "recording")
            if text in plain:
                return screen
            time.sleep(0.25)
        raise RuntimeError(f"Timed out waiting for {text!r}\n{plain}")

    tmux(
        "new-session",
        "-d",
        "-s",
        "recording",
        "-x",
        str(width),
        "-y",
        str(height),
        "-c",
        str(workspace),
        shlex.join([codex, "--no-daemon"]),
    )
    try:
        wait_for("⏳")
        diff = wait_for("+2 -1")
        if "\x1b[38;5;2m+2" not in diff or "\x1b[38;5;1m-1" not in diff:
            raise AssertionError("Expected green additions and red deletions")
        for index, (prompt, reply, amount) in enumerate(TURNS):
            tmux("send-keys", "-t", "recording", "-l", prompt)
            wait_for(prompt)
            time.sleep(0.4)
            tmux("send-keys", "-t", "recording", "Enter")
            wait_for(reply)
            acknowledge_turn(root / ".codex", observations, index, amount)
            footer = wait_for(FOOTERS[index])
            total, _, last_turn = FOOTERS[index].partition(" / ")
            if (
                f"\x1b[38;5;6m{total}" not in footer
                or f"\x1b[38;5;3m{last_turn}" not in footer
            ):
                raise AssertionError("Expected cyan and yellow cost segments")
            print(FOOTERS[index], flush=True)
    finally:
        tmux("kill-server", check=False)
        if frames:
            frames.append([frames[-1][0] + 2, "o", "\x1b[0m"])
        header = {
            "version": 2,
            "width": width,
            "height": height,
            "env": {"TERM": "xterm-256color"},
        }
        output.write_text(
            "".join(
                json.dumps(row, ensure_ascii=False) + "\n" for row in [header, *frames]
            )
        )


def acknowledge_turn(home, observations, index, amount):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        for rollout in (home / "sessions").rglob("*.jsonl"):
            lines = rollout.read_text().splitlines()
            rows = [json.loads(line) for line in lines]
            completed = [
                row["payload"]["turn_id"]
                for row in rows
                if row.get("type") == "event_msg"
                and row["payload"].get("type") in ("task_complete", "task_completed")
            ]
            if len(completed) > index:
                thread = rows[0]["payload"]["id"]
                trace = {"sessionId": thread, "traceId": f"trace-{index}"}
                observations.extend(
                    [
                        {
                            **trace,
                            "id": f"root-{index}",
                            "type": "AGENT",
                            "metadata": {"codex.turn_id": completed[index]},
                        },
                        {
                            **trace,
                            "id": f"gen-{index}",
                            "type": "GENERATION",
                            "totalCost": amount,
                        },
                    ]
                )
                Path(str(rollout) + ".langfuse").write_text("\n".join(completed) + "\n")
                return
        time.sleep(0.1)
    raise RuntimeError("The canned response did not produce a completed-turn receipt")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--codex", default=shutil.which("codex"))
    options = parser.parse_args()
    with TemporaryDirectory(prefix="cost-tmux-") as directory:
        record(Path(directory).resolve(), options.output, options.codex)
