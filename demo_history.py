"""Show what the built PALE Revisions backend returns for two fictional edits."""
import difflib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from demo_vault import create


def main():
    old = "The ferry left at six.\n"
    new = "The ferry left at seven.\n"
    with tempfile.TemporaryDirectory(prefix="pale-revisions-demo-") as scratch:
        root = Path(scratch)
        vault = root / "demo"
        create(vault)
        note = vault / "Example.md"
        note.write_text(new, encoding="utf-8")
        current = note.read_bytes()
        writer = vault / ".obsidian/plugins/pale-revisions/writer.py"
        with subprocess.Popen(
            [sys.executable, "-B", str(writer), str(root / "history"), uuid4().hex],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8"
        ) as process:
            def receive():
                line = process.stdout.readline()
                if not line:
                    raise RuntimeError("History backend exited without a response")
                return json.loads(line)

            def request(op, **fields):
                print(json.dumps(dict(op=op, **fields)), file=process.stdin, flush=True)
                reply = receive()
                if "error" in reply:
                    raise RuntimeError(reply["error"])
                return reply["result"]

            try:
                if not receive().get("ready"):
                    raise RuntimeError("History backend did not start")
                first, second = [
                    request("sample", id=uuid4().hex, path=note.name, text=version)
                    for version in (old, new)
                ]
                stream = request("list")[0]["stream"]
                previous = request("previous", stream=stream, seq=second)
                latest = request("read", stream=stream, seq=second)
                if previous != old or request("read", stream=stream, seq=first) != old or latest != new:
                    raise RuntimeError("The recovered revisions did not match the submitted edits")
                request("finish")
            finally:
                process.stdin.close()
            if process.wait() != 0:
                raise RuntimeError("History backend exited with an error")
        if note.read_bytes() != current:
            raise RuntimeError("Reading revisions changed the current note")
        print("".join(difflib.unified_diff(
            previous.splitlines(keepends=True), latest.splitlines(keepends=True),
            "Example.md (earlier)", "Example.md (current)")), end="")
        print("Current note: unchanged.")


if __name__ == "__main__":
    main()
