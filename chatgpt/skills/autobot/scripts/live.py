"""Retrieve a sealed reply from the owner's Autobot workflow. No webhook or provider keys."""
import base64
import io
import json
import re
import subprocess
import sys
import time
import zipfile

from nacl.exceptions import CryptoError
from nacl.public import PrivateKey, SealedBox

REPO = "dboalswork24/Autobot"


def api(path, payload=None):
    command = ["gh", "api", "repos/" + REPO + "/" + path]
    if payload is not None:
        command += ["--method", "POST", "--input", "-"]
    return subprocess.run(command, input=json.dumps(payload).encode() if payload else None,
                          capture_output=True, timeout=25, check=True).stdout


def fetch(mode, model="", condition="used"):
    if mode not in ("research", "recent") or condition not in ("used", "new"):
        raise ValueError("Unsupported mode or condition")
    if mode == "research" and (not re.fullmatch(r"[\w +.,()'-]{2,120}", model)
                               or "www." in model.lower()):
        raise ValueError("Use only the public product name and model")
    if mode == "recent" and model:
        raise ValueError("No model needed for recent scans")
    workflow = json.loads(api("actions/workflows/chat-research.yml"))
    if workflow["state"] != "active":
        raise RuntimeError("Workflow unavailable")
    key = PrivateKey.generate()
    recipient = bytes(key.public_key).hex()
    payload = dict(mode=mode, model=model, condition=condition, recipient=recipient)
    api("dispatches", {"event_type": "autobot_chat_v1", "client_payload": payload})
    for _ in range(24):
        time.sleep(5)
        artifacts = json.loads(api("actions/artifacts?name=autobot-" + recipient))["artifacts"]
        if artifacts:
            artifact = artifacts[0]
            try:
                raw = api("actions/artifacts/" + str(int(artifact["id"])) + "/zip")
            except subprocess.CalledProcessError:
                run = str(int(artifact["workflow_run"]["id"]))
                return read_sealed_log(run, key)
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                if archive.getinfo("response.bin").file_size > 2000000:
                    raise ValueError("Oversized response")
                return json.loads(SealedBox(key).decrypt(archive.read("response.bin")))
    raise TimeoutError("No report yet. Do not retry automatically, a lookup may have been used.")


def read_sealed_log(run, key):
    """Read the original reply without dispatching another paid lookup."""
    for _ in range(12):
        if json.loads(api(f"actions/runs/{run}"))["status"] == "completed":
            raw = api(f"actions/runs/{run}/logs")
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                info = next((f for f in archive.infolist()
                             if re.fullmatch(r"\d+_research\.txt", f.filename)), None)
                if not info or info.file_size > 8000000:
                    raise ValueError("Missing or oversized response")
                parts = re.findall(rb"AUTOBOT_SEALED_V1 ([A-Za-z0-9+/=]+)", archive.read(info))
                encrypted = base64.b64decode(b"".join(parts), validate=True)
                return json.loads(SealedBox(key).decrypt(encrypted))
        time.sleep(3)
    raise TimeoutError("Report still pending")


if __name__ == "__main__":
    try:
        print(json.dumps(fetch(**json.load(sys.stdin))))
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError, CryptoError, zipfile.BadZipFile):
        sys.exit("Live report unavailable. Check the workflow and GitHub access. Avoid duplicate requests.")
