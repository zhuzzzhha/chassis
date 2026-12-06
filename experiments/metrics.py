from collections import Counter, defaultdict
from statistics import median, quantiles

from experiments.dsl import attributes


def canonical_fields(dsl):
    actors = sorted(
        dsl["actors"],
        key=lambda a: (
            a["type"],
            a.get("role", ""),
            a.get("maneuver", ""),
            a.get("state", ""),
            a.get("placement", {}).get("relation", ""),
            a["id"],
        ),
    )
    counts = Counter()
    identifiers = {"ego": "ego"}
    for actor in actors:
        kind = actor["type"]
        counts[kind] += 1
        identifiers[actor["id"]] = f"{kind}_{counts[kind]}"

    result = {}
    for path, value in attributes(dsl):
        if path.startswith("actors."):
            _, actor, field = path.split(".", 2)
            path = f"actors.{identifiers[actor]}.{field}"
            if field.endswith(".reference_actor"):
                value = identifiers.get(value, value)
        result[path] = value
    return result


def same(left, right, threshold):
    if isinstance(left, list) and isinstance(right, list):
        if left == right:
            return True
        overlap = max(0, min(left[1], right[1]) - max(left[0], right[0]))
        union = max(left[1], right[1]) - min(left[0], right[0])
        return bool(union and overlap / union >= threshold)
    return left == right


def category(path):
    if path.startswith("environment."):
        return "environment"
    field = path.split(".", 2)[2]
    if field == "maneuver":
        return "maneuvers"
    if field.startswith(("placement.", "trigger.")):
        return "interactions"
    return "actors"


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def summarize(rows, threshold):
    counts = defaultdict(Counter)
    statuses = Counter(row["status"] for row in rows)
    groups = defaultdict(list)
    corpus = [row for row in rows if row["expected_status"] is None]
    challenge = [row for row in rows if row["expected_status"] is not None]
    for row in corpus:
        gold = canonical_fields(row["reference_dsl"])
        predicted = canonical_fields(row["dsl"]) if row["status"] == "valid" else {}
        for path in gold.keys() | predicted.keys():
            matched = (
                path in gold and path in predicted and same(gold[path], predicted[path], threshold)
            )
            for key in ("overall", category(path)):
                counts[key]["reference"] += path in gold
                counts[key]["predicted"] += path in predicted
                counts[key]["matched"] += matched
        groups[row["scenario_group_id"]].append(predicted or None)

    paraphrases = [
        (left, right)
        for group in groups.values()
        for index, left in enumerate(group)
        for right in group[index + 1 :]
    ]
    supported = [row for row in challenge if row["expected_status"] == "valid"]
    outside = [row for row in challenge if row["expected_status"] == "unsupported_scenario"]
    refused = [row for row in challenge if row["status"] == "unsupported_scenario"]
    needs_clarification = [
        row for row in challenge if row["expected_status"] == "needs_clarification"
    ]
    initially_invalid = [row for row in rows if row["attempts"] and row["attempts"][0]["errors"]]
    attempts = [attempt for row in rows for attempt in row["attempts"]]
    llm_rows = [row for row in rows if row["attempts"]]
    generated = [row for row in rows if row["dsl"] is not None or row["status"] == "invalid"]
    latencies = [row["seconds"] for row in rows]
    metrics = {}
    for key in ("overall", "environment", "actors", "maneuvers", "interactions"):
        values = counts[key]
        metrics[key] = {
            **dict(values),
            "precision": ratio(values["matched"], values["predicted"]),
            "recall": ratio(values["matched"], values["reference"]),
            "f1": ratio(2 * values["matched"], values["reference"] + values["predicted"]),
        }

    return {
        "requests": len(rows),
        "corpus_requests": len(corpus),
        "status_counts": dict(statuses),
        "corpus_valid_rate": ratio(sum(row["status"] == "valid" for row in corpus), len(corpus)),
        "schema_valid_rate_given_generation": ratio(
            sum("schema" not in row["errors"] for row in generated), len(generated)
        ),
        "internally_consistent_rate_given_generation": ratio(
            sum(
                not row["errors"].keys() & {"schema", "references", "ranges", "triggers"}
                for row in generated
            ),
            len(generated),
        ),
        "attributes": metrics,
        "paraphrase_pairs": len(paraphrases),
        "paraphrase_agreement": ratio(
            sum(left is not None and left == right for left, right in paraphrases), len(paraphrases)
        ),
        "scope": {
            "requests": len(challenge),
            "supported": len(supported),
            "unsupported": len(outside),
            "needs_clarification": len(needs_clarification),
            "refusal_precision": ratio(
                sum(row["expected_status"] == "unsupported_scenario" for row in refused),
                len(refused),
            ),
            "refusal_recall": ratio(
                sum(row["status"] == "unsupported_scenario" for row in outside), len(outside)
            ),
            "false_refusal_rate": ratio(
                sum(row["status"] == "unsupported_scenario" for row in supported), len(supported)
            ),
            "supported_valid_rate": ratio(
                sum(row["status"] == "valid" for row in supported), len(supported)
            ),
            "missed_refusals_with_valid_dsl": sum(row["status"] == "valid" for row in outside),
            "clarification_recall": ratio(
                sum(row["status"] == "needs_clarification" for row in needs_clarification),
                len(needs_clarification),
            ),
        },
        "initially_invalid_llm_outputs": len(initially_invalid),
        "repair_success_rate": ratio(
            sum(row["status"] == "valid" for row in initially_invalid), len(initially_invalid)
        ),
        "mean_repairs_per_generated_request": ratio(
            sum(max(0, len(row["attempts"]) - 1) for row in rows),
            len(llm_rows),
        ),
        "latency_seconds": {
            "median": median(latencies),
            "p95": quantiles(latencies, n=20, method="inclusive")[-1]
            if len(latencies) > 1
            else latencies[0],
            "llm_requests_median": median([row["seconds"] for row in llm_rows])
            if llm_rows
            else None,
            "first_generation_median": median(
                [row["attempts"][0]["seconds"] for row in rows if row["attempts"]]
            )
            if attempts
            else None,
        },
        "generated_tokens": sum(attempt["response"].get("eval_count", 0) for attempt in attempts),
    }
