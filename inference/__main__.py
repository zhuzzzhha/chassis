import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore
from urllib.error import URLError

from inference import DEFAULT_CONFIG, BackendUnavailable, ScenarioAuthor

MAX_BODY = 16384


def serve(author, host, port, concurrency):
    slots = BoundedSemaphore(concurrency)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def log_message(self, format, *args):
            pass

        def reply(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                self.reply(200, {"status": "ok", "backend": author.backend})
            else:
                self.reply(404, {"status": "not_found"})

        def do_POST(self):
            if self.path != "/v1/scenarios":
                self.reply(404, {"status": "not_found"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size > MAX_BODY:
                    self.reply(413, {"status": "payload_too_large"})
                    return
                if size <= 0 or self.headers.get("Transfer-Encoding"):
                    raise ValueError
                payload = json.loads(self.rfile.read(size).decode("utf-8"))
                if not isinstance(payload, dict) or set(payload) != {"text"}:
                    raise ValueError
            except (ValueError, RecursionError):
                self.reply(400, {"status": "bad_request", "reason": "Expected JSON with text"})
                return
            if not slots.acquire(blocking=False):
                self.reply(503, {"status": "overloaded"})
                return
            try:
                result = author.generate(payload["text"])
            except ValueError as error:
                self.reply(400, {"status": "bad_request", "reason": str(error)})
            except TimeoutError:
                self.reply(504, {"status": "timeout"})
            except BackendUnavailable:
                self.reply(502, {"status": "backend_unavailable"})
            else:
                self.reply(200, result)
            finally:
                slots.release()

    with ThreadingHTTPServer((host, port), Handler) as server:
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description="Scenario Author inference")
    parser.add_argument("--backend", choices=("ollama", "baseline"), default="ollama")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    commands = parser.add_subparsers(dest="command", required=True)
    predict = commands.add_parser("predict")
    predict.add_argument("text")
    server = commands.add_parser("serve")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8080)
    server.add_argument("--concurrency", type=int, default=1)
    args = parser.parse_args()
    if args.command == "serve" and args.concurrency < 1:
        parser.error("--concurrency must be positive")
    try:
        author = ScenarioAuthor(args.backend, args.config)
        if args.command == "predict":
            result = author.generate(args.text)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(result["status"] == "invalid")
        serve(author, args.host, args.port, args.concurrency)
    except KeyboardInterrupt:
        return 0
    except (OSError, URLError, ValueError, RuntimeError, BackendUnavailable) as error:
        parser.exit(1, f"Inference error: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
