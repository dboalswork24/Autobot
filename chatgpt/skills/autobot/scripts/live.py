"""Retrieve a sealed reply from the owner's Autobot workflow. No webhook or provider keys."""
import io
import json
import re
import subprocess
import sys
import time
import zipfile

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
            raw = api("actions/artifacts/" + str(int(artifacts[0]["id"])) + "/zip")
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                if archive.getinfo("response.bin").file_size > 2000000:
                    raise ValueError("Oversized response")
                return json.loads(SealedBox(key).decrypt(archive.read("response.bin")))
    raise TimeoutError("No report yet. Do not retry automatically, a lookup may have been used.")


if __name__ == "__main__":
    try:
        print(json.dumps(fetch(**json.load(sys.stdin))))
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
        sys.exit("Live report unavailable. Check the workflow and GitHub access. Avoid duplicate requests.")
