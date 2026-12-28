import json
import platform
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from inference.benchmark import run

out = Path("experiments/runs/http-llm/results.json")
host = "http://127.0.0.1:8081"
ollama = "http://127.0.0.1:11434"
with urlopen(ollama + "/api/tags", timeout=5) as response:
    model = next(m for m in json.load(response)["models"] if m["name"] == "qwen2.5:7b-instruct-q4_K_M")
with urlopen(ollama + "/api/version", timeout=5) as response:
    version = json.load(response)["version"]
with urlopen(ollama + "/api/ps", timeout=5) as response:
    loaded = json.load(response)["models"]
results = {
    "platform": platform.platform(),
    "python": platform.python_version(),
    "ollama": version,
    "model": model,
    "was_loaded": any(m["digest"] == model["digest"] for m in loaded),
    "slots": 2,
    "batches": [],
}

with subprocess.Popen(
    [sys.executable, "-m", "inference", "serve", "--port", "8081", "--concurrency", "2"]
) as server:
    try:
        for _ in range(100):
            if server.poll() is not None:
                raise RuntimeError(f"Inference server exited with {server.returncode}")
            try:
                with urlopen(host + "/health", timeout=1) as response:
                    assert json.load(response)["backend"] == "ollama"
                    break
            except URLError:
                time.sleep(0.1)
        else:
            raise TimeoutError("Inference server did not start")

        for label, count, clients in (("first_request", 1, 1), ("sequential", 8, 1), ("parallel", 8, 2)):
            result = run(host + "/v1/scenarios", count, clients)
            results["batches"].append({"label": label, **result})
            out.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
            print(label, json.dumps(result), flush=True)
    finally:
        server.terminate()
