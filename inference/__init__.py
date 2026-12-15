"""Runtime API for Scenario Author."""

import unicodedata
from time import perf_counter
from urllib.error import URLError

import yaml

from experiments.evaluate import ROOT, load_corpus, predict_row
from experiments.model import Ollama

MAX_TEXT = 1000
DEADLINE_SECONDS = 30
DEFAULT_CONFIG = ROOT / "experiments/config-local.yaml"


class BackendUnavailable(Exception):
    """The configured model backend failed to provide a usable response."""


class ScenarioAuthor:
    def __init__(self, backend="ollama", config=DEFAULT_CONFIG):
        self.backend = backend
        self.pool = []
        if backend == "ollama":
            settings = yaml.safe_load(config.read_text(encoding="utf-8"))
            self.url = settings["ollama_url"]
            self.settings = settings["llm"]
            Ollama(self.url, self.settings, deadline=perf_counter() + DEADLINE_SECONDS).metadata()
            datasets, _ = load_corpus()
            self.pool = datasets["few_shot_pool"]
        elif backend != "baseline":
            raise ValueError(f"Unknown backend: {backend}")

    def generate(self, text):
        start = perf_counter()
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            raise ValueError(f"Expected non-empty text of at most {MAX_TEXT} characters")
        text = unicodedata.normalize("NFC", text).strip()
        deadline = start + DEADLINE_SECONDS
        model = (
            Ollama(self.url, self.settings, deadline=deadline) if self.backend == "ollama" else None
        )
        try:
            result = predict_row({"request_id": "inference", "text": text}, self.pool, model)
        except URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise TimeoutError("Inference deadline exceeded") from error
            raise BackendUnavailable("Ollama request failed") from error
        except (ValueError, KeyError, TypeError) as error:
            raise BackendUnavailable("Ollama returned an unusable response") from error
        if perf_counter() >= deadline:
            raise TimeoutError("Inference deadline exceeded")
        return {
            "status": result["status"],
            "reason": result["reason"],
            "dsl": result["dsl"] if result["status"] == "valid" else None,
            "errors": result["errors"],
            "attempts": len(result["attempts"]),
            "example_ids": result["example_ids"],
            "seconds": perf_counter() - start,
        }
