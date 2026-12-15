import json
import re
from time import perf_counter
from urllib.request import Request, urlopen

from experiments.baseline import ACTORS, tokens
from experiments.dsl import Scenario, attributes, validate

SCHEMA = Scenario.model_json_schema()
SUPPORTED_EXAMPLE_CLASSES = {
    "pedestrian_crossing",
    "occlusion",
    "lane_change",
    "lead_braking",
    "intersection",
}
SYSTEM = """Переведи запрос в JSON по схеме чернового CHASSIS DSL 0.1.
operation всегда add. ego — неявный участник, не добавляй его в actors.
Скорости в м/с, TTC в секундах, дистанции в метрах. Точное число запиши как [x,x].
Сохраняй всех явно указанных участников, манёвры, размещение и триггеры.
Опускай необязательные поля, если значения неизвестны.
Для каждого конечного поля, кроме operation и идентификаторов, укажи дословную цитату
из текущего запроса в provenance или внеси поле в assumptions с причиной.
Ключи: actors.<id>.<поле>, actors.<id>.placement.<поле>, actors.<id>.trigger.<поле>,
environment.<поле>. Допущения — список объектов field и reason. Не используй цитаты из примеров.
Поле placement.reference_actor указывает на участника, относительно которого задана позиция.
Примеры показывают семантические поля. Их пустые provenance и assumptions — черновая разметка.
Формат атрибуции: {"provenance":{"actors.car_1.type":"машина"},"assumptions":
[{"field":"actors.car_1.placement.anchor","reason":"Манёвр задан относительно полосы ego"}]}.
Цитата "машина" допустима только если это точная подстрока текущего запроса.
Элементы массива actors могут ссылаться друг на друга по id.
JSON Schema: """


def select_examples(text, pool, limit):
    def terms(value):
        return {word for word, _ in tokens(value) if len(word) > 2}

    query = terms(text)
    candidates = []
    for row in pool:
        if row["scenario_class"] in SUPPORTED_EXAMPLE_CLASSES:
            example = terms(row["text"])
            similarity = len(query & example) / max(1, len(query | example))
            candidates.append((-similarity, row["request_id"], row))
    selected = []
    seen = set()
    for _, _, row in sorted(candidates):
        if len(selected) == limit:
            break
        if row["scenario_group_id"] not in seen:
            selected.append(row)
            seen.add(row["scenario_group_id"])
    return selected


def clarification(text):
    if not any(word in ACTORS for word, _ in tokens(text)):
        return "Укажите участника сценария."
    return None


def attribution_request(dsl, text):
    fields = dict(attributes(dsl))
    citations = {
        path: snippet
        for path, snippet in dsl["provenance"].items()
        if path in fields and snippet.strip() and snippet in text
    }
    assumptions = {
        item["field"]: item["reason"]
        for item in dsl["assumptions"]
        if item["field"] in fields and item["field"] not in citations and item["reason"].strip()
    }
    missing = {
        path: value
        for path, value in fields.items()
        if path not in citations and path not in assumptions
    }
    words = list(re.finditer(r"\S+", text))
    quotes = sorted(
        {
            text[words[start].start() : words[end].end()]
            for start in range(len(words))
            for end in range(start, min(start + 5, len(words)))
        }
    )
    schema = {
        "type": "object",
        "$defs": {
            "evidence": {
                "anyOf": [
                    {"type": "string", "enum": quotes},
                    {
                        "type": "object",
                        "properties": {"reason": {"type": "string", "minLength": 1}},
                        "required": ["reason"],
                        "additionalProperties": False,
                    },
                ]
            }
        },
        "properties": {path: {"$ref": "#/$defs/evidence"} for path in missing},
        "required": list(missing),
        "additionalProperties": False,
    }
    instruction = (
        "Для каждого ключа из fields верни дословный фрагмент request, который подтверждает "
        "значение. Сохраняй регистр и пунктуацию. Если значение выведено из контекста "
        "и нет подходящей цитаты, верни объект с непустым reason. Верни JSON со всеми "
        "ключами из fields."
    )
    messages = [
        {"role": "system", "content": instruction},
        {
            "role": "user",
            "content": json.dumps({"request": text, "fields": missing}, ensure_ascii=False),
        },
    ]
    clean = {
        **dsl,
        "provenance": citations,
        "assumptions": [{"field": path, "reason": reason} for path, reason in assumptions.items()],
    }
    return clean, schema, messages


def apply_attribution(dsl, raw, allowed):
    try:
        evidence = json.loads(raw)
    except ValueError:
        return dsl
    if isinstance(evidence, dict):
        for path, citation in evidence.items():
            if path not in allowed:
                continue
            if isinstance(citation, str):
                dsl["provenance"][path] = citation
            elif isinstance(citation, dict) and isinstance(citation.get("reason"), str):
                dsl["assumptions"].append({"field": path, "reason": citation["reason"]})
    return dsl


class ScenarioModel:
    def __init__(self, settings):
        self.settings = settings

    def predict(self, text, pool):
        examples = select_examples(text, pool, self.settings["examples"])
        context = [{"text": row["text"], "dsl": row["reference_dsl"]} for row in examples]
        messages = [
            {"role": "system", "content": SYSTEM + json.dumps(SCHEMA, ensure_ascii=False)},
            {
                "role": "user",
                "content": json.dumps({"examples": context, "request": text}, ensure_ascii=False),
            },
        ]
        attempts = []
        result, errors = None, {}
        for iteration in range(self.settings["repairs"] + 1):
            focused = iteration > 0 and result is not None and errors.keys() == {"traceability"}
            if focused:
                clean, repair_schema, repair_messages = attribution_request(result, text)
            start = perf_counter()
            payload, response, raw = self.chat(
                repair_messages if focused else messages.copy(),
                repair_schema if focused else SCHEMA,
            )
            elapsed = perf_counter() - start
            candidate = (
                json.dumps(apply_attribution(clean, raw, repair_schema["required"]))
                if focused
                else raw
            )
            result, errors = validate(candidate, text)
            attempts.append(
                {
                    "stage": "attribution_repair" if focused else "generation",
                    "request": payload,
                    "response": response,
                    "seconds": elapsed,
                    "errors": errors,
                }
            )
            if not errors:
                break
            if not focused and iteration < self.settings["repairs"]:
                messages.extend(
                    [
                        {"role": "assistant", "content": raw},
                        {
                            "role": "user",
                            "content": (
                                "Исправь JSON для исходного запроса по ошибкам валидатора. "
                                "Верни полный исправленный JSON. "
                                + json.dumps(errors, ensure_ascii=False)
                            ),
                        },
                    ]
                )
        return result, errors, attempts, [row["request_id"] for row in examples]


class Ollama(ScenarioModel):
    def __init__(self, base_url, settings, *, deadline=None):
        self.deadline = deadline
        self.base_url = base_url.rstrip("/")
        super().__init__(settings)

    def request(self, route, payload=None):
        data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        request = Request(
            self.base_url + "/api/" + route, data=data, headers={"Content-Type": "application/json"}
        )
        timeout = self.settings["timeout_seconds"]
        if self.deadline is not None:
            remaining = self.deadline - perf_counter()
            if remaining <= 0:
                raise TimeoutError("Inference deadline exceeded")
            timeout = min(timeout, remaining)
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)

    def metadata(self):
        model = self.settings["model"]
        registry = self.request("tags")
        entry = next((item for item in registry["models"] if item["name"] == model), None)
        if entry is None:
            raise RuntimeError(f"Модель {model} отсутствует на сервере Ollama.")
        if entry["digest"] != self.settings["model_digest"]:
            raise RuntimeError(f"Неверный digest модели {model}: {entry['digest']}")
        return {"ollama": self.request("version")["version"], "model": entry}

    def chat(self, messages, schema):
        payload = {
            "model": self.settings["model"],
            "format": schema,
            "stream": False,
            "options": {
                "temperature": 0,
                "seed": self.settings["seed"],
                "num_ctx": 4096,
                "num_predict": 1024,
            },
            "messages": messages,
        }
        response = self.request("chat", payload)
        return payload, response, response["message"]["content"]
