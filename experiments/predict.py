import argparse
import json
import os
import unicodedata
from urllib.error import URLError

from experiments.deepseek import DeepSeek
from experiments.evaluate import load_corpus, predict_row


def main():
    parser = argparse.ArgumentParser(
        description="Сгенерировать черновой CHASSIS DSL через DeepSeek."
    )
    parser.add_argument("text", help="Описание дорожного сценария")
    parser.add_argument("--model", default="deepseek-flash", help="Идентификатор модели DeepSeek")
    args = parser.parse_args()
    text = unicodedata.normalize("NFC", args.text).strip()
    if not text:
        parser.error("Укажите текст запроса.")
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        parser.error("Задайте переменную окружения DEEPSEEK_API_KEY.")
    datasets, _ = load_corpus()
    try:
        result = predict_row(
            {"request_id": "cli", "text": text},
            datasets["few_shot_pool"],
            DeepSeek(api_key, args.model),
        )
    except (URLError, TimeoutError) as error:
        parser.exit(1, f"Ошибка API DeepSeek ({error}).\n")
    output = {key: result[key] for key in ("status", "reason", "dsl", "errors", "seconds")}
    print(json.dumps(output, ensure_ascii=False, indent=2))
    if result["status"] == "invalid":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
