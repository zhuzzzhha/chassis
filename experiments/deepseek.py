import json
from urllib.request import Request, urlopen

from experiments.model import SCHEMA, ScenarioModel


class DeepSeek(ScenarioModel):
    def __init__(self, api_key, model="deepseek-flash"):
        super().__init__({"model": model, "examples": 3, "repairs": 2})
        self.api_key = api_key

    def chat(self, messages, schema):
        if schema is not SCHEMA:
            messages = [
                {
                    "role": "system",
                    "content": messages[0]["content"]
                    + "\nJSON Schema: "
                    + json.dumps(schema, ensure_ascii=False),
                },
                *messages[1:],
            ]
        payload = {
            "model": self.settings["model"],
            "messages": messages,
            "response_format": {"type": "json_object"},
            "thinking": {"type": "disabled"},
            "temperature": 0,
            "max_tokens": 2048,
        }
        request = Request(
            "https://api.deepseek.com/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode(),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )
        with urlopen(request, timeout=180) as connection:
            response = json.load(connection)
        return payload, response, response["choices"][0]["message"]["content"] or ""
