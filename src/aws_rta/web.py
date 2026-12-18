import json
import logging
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .web_benchmark import BenchmarkConflict, WebBenchmark, state_lock

HOST = "127.0.0.1"
UI_ROOT = Path(__file__).with_name("web_ui")
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
CSP = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
logger = logging.getLogger(__name__)


def parse_stacks(arguments, models):
    stacks: dict[str, str] = {}
    for argument in arguments:
        key, separator, stack = argument.partition("=")
        if not separator or key not in models or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,127}", stack):
            raise ValueError(f"無効なスタック指定です: {argument}。--stack MODEL=STACK を使ってください。")
        if key in stacks or stack in stacks.values():
            raise ValueError("モデルと検証スタックは重複できません。")
        stacks[key] = stack
    if len(stacks) < 2:
        raise ValueError("検証スタックを割り当てたモデルが2つ以上必要です。")
    return stacks


class BenchmarkServer(ThreadingHTTPServer):
    def __init__(self, port, benchmark):
        self.benchmark = benchmark
        super().__init__((HOST, port), BenchmarkHandler)


class BenchmarkHandler(BaseHTTPRequestHandler):
    server: BenchmarkServer  # type: ignore[assignment]

    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def _content(self, status, content_type, data):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, value):
        self._content(status, "application/json; charset=utf-8",
                      json.dumps(value, ensure_ascii=False, allow_nan=False).encode())

    def _allowed_host(self):
        return self.headers.get_all("Host") == [f"{HOST}:{self.server.server_port}"]

    def do_GET(self):
        if not self._allowed_host():
            self._json(403, {"error": "ローカルのアドレスで開いてください。"})
        elif self.path == "/api/status":
            self._json(200, self.server.benchmark.snapshot())
        elif self.path in ASSETS:
            filename, content_type = ASSETS[self.path]
            self._content(200, content_type, (UI_ROOT / filename).read_bytes())
        else:
            self._json(404, {"error": "ページが見つかりません。"})

    def do_POST(self):
        origin = f"http://{HOST}:{self.server.server_port}"
        if not self._allowed_host() or self.headers.get_all("Origin") != [origin]:
            self._json(403, {"error": "この画面から操作してください。"})
            return
        if self.path not in ("/api/start", "/api/resume", "/api/reset"):
            self._json(404, {"error": "ページが見つかりません。"})
            return
        try:
            self._apply_action()
        except BenchmarkConflict as error:
            self._json(409, {"error": str(error)})
        except (TypeError, ValueError) as error:
            self._json(400, {"error": str(error)})
        except OSError:
            logger.exception("Could not save benchmark state")
            self._json(500, {"error": "実行状態を保存できません。保存先を確認してください。"})
        else:
            self._json(202, {"accepted": True})

    def _apply_action(self):
        length = int(self.headers.get("Content-Length", 0))
        if (not 1 <= length <= 4096 or self.headers.get("Transfer-Encoding")
                or self.headers.get_content_type() != "application/json"):
            raise ValueError("無効な操作リクエストです。")
        try:
            body = json.loads(self.rfile.read(length))
        except (UnicodeError, ValueError) as error:
            raise ValueError("操作リクエストを読み取れません。") from error
        if self.path == "/api/start":
            if (not isinstance(body, dict) or set(body) != {"models"}
                    or not isinstance(body["models"], list)
                    or not all(isinstance(key, str) for key in body["models"])):
                raise ValueError("モデルの指定を確認してください。")
            self.server.benchmark.start(body["models"])
        elif self.path == "/api/resume" and body == {}:
            self.server.benchmark.resume()
        elif self.path == "/api/reset" and body == {}:
            self.server.benchmark.reset()
        else:
            raise ValueError("実行条件は開始時の設定を使用します。")

    def log_request(self, code="-", size="-"):
        if self.path != "/api/status":
            super().log_request(code, size)


def serve(settings, state_file, port, show_url):
    path = state_file.resolve()
    with state_lock(path):
        benchmark = WebBenchmark(settings, path)
        with BenchmarkServer(port, benchmark) as server:
            show_url(f"http://{HOST}:{server.server_port}")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                benchmark.stop()
