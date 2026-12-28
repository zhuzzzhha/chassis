import argparse
import hashlib
import json
import platform
import subprocess
import sys
import unicodedata
from pathlib import Path
from time import perf_counter

import yaml

from experiments.baseline import predict, scope
from experiments.dsl import validate
from experiments.metrics import summarize
from experiments.model import Ollama, clarification

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "chassis_corpus/data"
SPLITS = ("few_shot_pool", "dev", "test")


def load_corpus():
    inputs = [DATA / f"{split}.jsonl" for split in SPLITS]
    if not all(path.exists() for path in inputs):
        subprocess.run([sys.executable, str(DATA.parent / "build_corpus.py")], check=True)

    groups = {}
    seen = set()
    datasets = {}
    hashes = {}
    for split, path in zip(SPLITS, inputs, strict=True):
        content = path.read_bytes()
        hashes[split] = hashlib.sha256(content).hexdigest()
        rows = [json.loads(line) for line in content.splitlines() if line.strip()]
        for row in rows:
            request_id = row["request_id"]
            if row["split"] != split or request_id in seen:
                raise ValueError(f"Некорректный сплит или повтор ID: {request_id}")
            seen.add(request_id)
            for key in ("scenario_group_id", "paraphrase_group_id"):
                group = (key, row[key])
                if groups.setdefault(group, split) != split:
                    raise ValueError(f"Группа пересекает сплиты: {group}")
            reference = ("reference_dsl", json.dumps(row["reference_dsl"], sort_keys=True))
            if groups.setdefault(reference, split) != split:
                raise ValueError(f"Эталонный DSL пересекает сплиты: {request_id}")
            row["text"] = unicodedata.normalize("NFC", row["text"]).strip()
            if not row["text"]:
                raise ValueError(f"Пустой запрос: {request_id}")
        datasets[split] = rows
    return datasets, hashes


def predict_row(row, pool, model):
    start = perf_counter()
    text = row["text"]
    status, reason = "invalid", None
    dsl, errors, attempts, example_ids = None, {}, [], []
    raw = None
    if decision := scope(text):
        status, reason = decision
    elif model is not None:
        if reason := clarification(text):
            status = "needs_clarification"
        else:
            dsl, errors, attempts, example_ids = model.predict(text, pool)
            status = "invalid" if errors else "valid"
    else:
        raw, status, reason = predict(text)
        if raw is not None:
            dsl, errors = validate(json.dumps(raw, ensure_ascii=False), text)
            status = "invalid" if errors else "valid"
    return {
        "request_id": row["request_id"],
        "text": text,
        "scenario_group_id": row.get("scenario_group_id"),
        "scenario_class": row.get("scenario_class"),
        "expected_status": row.get("expected_status"),
        "reference_dsl": row.get("reference_dsl"),
        "status": status,
        "reason": reason,
        "dsl": dsl,
        "errors": errors,
        "baseline_output": raw,
        "example_ids": example_ids,
        "attempts": attempts,
        "seconds": perf_counter() - start,
    }


def main():
    parser = argparse.ArgumentParser(description="Сравнение бейзлайна и few-shot LLM.")
    parser.add_argument("--model", choices=("baseline", "zero-shot", "llm"), required=True)
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--config", type=Path, default=ROOT / "experiments/config.yaml")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    settings = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    datasets, hashes = load_corpus()
    scope_path = ROOT / "experiments/scope_cases.yaml"
    scope_content = scope_path.read_bytes()
    challenge = yaml.safe_load(scope_content)[args.split]
    if args.model == "zero-shot":
        settings["llm"].update(examples=0, repairs=0)
    model = Ollama(settings["ollama_url"], settings["llm"]) if args.model != "baseline" else None
    metadata = model.metadata() if model else {}
    args.output.mkdir(parents=True, exist_ok=True)
    metadata.update(
        {
            "method": args.model,
            "split": args.split,
            "config": settings,
            "data_sha256": hashes,
            "scope_sha256": hashlib.sha256(scope_content).hexdigest(),
            "platform": platform.platform(),
            "python": platform.python_version(),
        }
    )
    stem = f"{args.model}-{args.split}"
    predictions = []
    summary = args.output / f"{stem}.json"
    summary.unlink(missing_ok=True)
    with (args.output / f"{stem}.jsonl").open("w", encoding="utf-8") as log:
        for row in datasets[args.split] + challenge:
            result = predict_row(row, datasets["few_shot_pool"], model)
            print(f"{row['request_id']} {result['status']} {result['seconds']:.2f}s", flush=True)
            print(json.dumps(result, ensure_ascii=False), file=log, flush=True)
            predictions.append(result)
    if model is not None:
        running_models = model.request("ps")["models"]
        metadata["runtime_model"] = next(
            (
                entry
                for entry in running_models
                if entry["digest"] == settings["llm"]["model_digest"]
            ),
            None,
        )
    metrics = summarize(predictions, settings["interval_iou"])
    summary.write_text(
        json.dumps({"run": metadata, "metrics": metrics}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
