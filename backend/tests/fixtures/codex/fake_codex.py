"""A stand-in for the Codex CLI, for integration tests.

Help and feature output are the real outputs of codex-cli 0.162.1 (files next to this
script). ``exec`` records its argv, stdin, and cwd to ``$FAKE_CODEX_STATE/calls.jsonl``
and prints a JSONL event stream chosen by ``$FAKE_CODEX_SCENARIO``:

    success      a tool call to the Mixsmith MCP server, a reply, turn.completed
    usage_limit  the real events Codex printed when the account hit its usage limit
    crash        nothing on stdout, an error on stderr, exit 2
    hang         thread.started, then waits (and starts a child process) until killed
    plan         structured planning: saves the --output-schema file, answers $FAKE_CODEX_PLAN

``$FAKE_CODEX_LOGIN`` is "chatgpt" (default), "api_key", or "none".
``$FAKE_CODEX_OLD=1`` pretends to be an old CLI without ``--json``.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = Path(os.environ["FAKE_CODEX_STATE"])
THREAD_ID = "01a29f3c-d284-7ee1-87b3-0959ae8f2b73"


def out(event: dict) -> None:
    print(json.dumps(event), flush=True)


def fixture(name: str) -> str:
    return (HERE / name).read_text()


def main(argv: list[str]) -> int:
    old = os.environ.get("FAKE_CODEX_OLD") == "1"
    if argv[:1] in (["--version"], ["-V"]):
        print(os.environ.get("FAKE_CODEX_VERSION", fixture("version.txt").strip()))
        return 0
    if argv == ["exec", "--help"]:
        text = fixture("exec-help.txt")
        print(text.replace("--json", "--jsonl-old") if old else text)
        return 0
    if argv == ["exec", "resume", "--help"]:
        print(fixture("exec-resume-help.txt"))
        return 0
    if argv == ["features", "list"]:
        print(fixture("features-list.txt"))
        return 0
    if argv == ["debug", "--help"]:
        print(fixture("debug-help.txt"))
        return 0
    if argv == ["debug", "models"]:
        print(
            json.dumps(
                {
                    "models": [
                        {
                            "slug": "gpt-6.1-terra",
                            "display_name": "GPT-6.1 Terra",
                            "visibility": "list",
                            "context_window": 500000,
                        },
                        {
                            "slug": "codex-auto-review",
                            "visibility": "hide",
                            "context_window": 272000,
                        },
                    ]
                }
            )
        )
        return 0
    if argv == ["login", "status"]:
        login = os.environ.get("FAKE_CODEX_LOGIN", "chatgpt")
        if login == "none":
            print("Not logged in", file=sys.stderr)
            return 1
        print("Logged in using ChatGPT" if login == "chatgpt" else "Logged in using an API key")
        return 0
    if argv[:1] == ["exec"]:
        return run_exec(argv)
    print(f"fake codex: unexpected arguments {argv}", file=sys.stderr)
    return 2


def run_exec(argv: list[str]) -> int:
    stdin = sys.stdin.read()
    with (STATE / "calls.jsonl").open("a") as handle:
        handle.write(json.dumps({"argv": argv, "stdin": stdin, "cwd": os.getcwd()}) + "\n")
    scenario = os.environ.get("FAKE_CODEX_SCENARIO", "success")
    resume = argv[1:2] == ["resume"]
    if scenario == "usage_limit":
        sys.stdout.write(fixture("usage-limit-events.jsonl"))
        print("Reading additional input from stdin...", file=sys.stderr)
        return 1
    if scenario == "crash":
        print("error: something broke inside codex", file=sys.stderr)
        return 2
    out({"type": "thread.started", "thread_id": THREAD_ID})
    out({"type": "turn.started"})
    if scenario == "hang":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        (STATE / "child.pid").write_text(str(child.pid))
        time.sleep(120)
        return 0
    call = {
        "id": "item_1",
        "type": "mcp_tool_call",
        "server": "mixsmith",
        "tool": "get_session",
        "arguments": {"project_id": "p", "session_id": 1},
        "status": "in_progress",
    }
    out({"type": "item.started", "item": call})
    out(
        {
            "type": "item.completed",
            "item": {
                **call,
                "status": "completed",
                "result": {"content": [{"type": "text", "text": '{"revision": 3}'}]},
            },
        }
    )
    if scenario == "plan":
        # Structured planning: record the schema Codex was given, answer with the plan JSON.
        if "--output-schema" in argv:
            schema = Path(argv[argv.index("--output-schema") + 1])
            (STATE / "plan-schema.json").write_text(schema.read_text())
        plan = os.environ.get("FAKE_CODEX_PLAN", "{}")
        out(
            {
                "type": "item.completed",
                "item": {"id": "item_2", "type": "agent_message", "text": plan},
            }
        )
        out({"type": "turn.completed", "usage": {"input_tokens": 900, "output_tokens": 60}})
        return 0
    text = "Resumed: the mix looks balanced." if resume else "The vocal sits 2 dB low."
    out({"type": "item.completed", "item": {"id": "item_2", "type": "agent_message", "text": text}})
    # Like the real CLI (0.162.1), a resumed thread reports the total of all its turns.
    tokens, written = (3000, 95) if resume else (1200, 40)
    out(
        {
            "type": "turn.completed",
            "usage": {"input_tokens": tokens, "cached_input_tokens": 0, "output_tokens": written},
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
