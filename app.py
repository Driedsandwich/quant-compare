"""Loopback-only stdlib server. No request-body/path logs and no permanent input storage."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import argparse
import hmac
import json
import secrets

from beta_service import (CASES, MAX_BODY_BYTES, ROOT, VERSION, InputError,
                          compare_texts, sample_payload, strict_json)
from result_report import render_report


DOWNLOADS = {"/" + name: name for name in ("README.md", "INPUT_GUIDE.md", "FEEDBACK.md", "LICENSE", "TESTED.md")}
DOWNLOADS.update({"/templates/" + name: "templates/" + name for name in ("meta.json", "returns.csv")})
DOWNLOADS.update({f"/samples/{case}/{side}/{name}": f"samples/{case}/{side}/{name}"
                  for case in CASES for side in ("A", "B") for name in ("meta.json", "returns.csv")})
STATIC = {"/": ("web/index.html", "text/html; charset=utf-8"),
          "/INTRO.html": ("INTRO.html", "text/html; charset=utf-8"),
          "/app.js": ("web/app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("web/style.css", "text/css; charset=utf-8"),
          "/favicon.svg": ("web/favicon.svg", "image/svg+xml"),
          "/release_config.json": ("release_config.json", "application/json; charset=utf-8")}


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, port=0):
        super().__init__(("127.0.0.1", port), Handler)
        self.csrf_token = secrets.token_urlsafe(32)
        self.origin = f"http://127.0.0.1:{self.server_port}"

    def handle_error(self, request, client_address):
        # Base class prints exception tracebacks. Input-derived details are intentionally omitted.
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "QuantCompare/0.1.0-beta.1"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, format, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self._error(code, "HTTP_REQUEST_ERROR", "HTTPリクエストを受け付けられません。", "起動時に表示されたURLをブラウザで開き直してください。")

    def _send(self, status, body, content_type, attachment=None, static_intro=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        policy = ("default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
                  if static_intro else
                  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Content-Security-Policy", policy)
        self.send_header("Connection", "close")
        if attachment:
            self.send_header("Content-Disposition", 'attachment; filename="' + attachment + '"')
        self.end_headers()
        self.close_connection = True
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, payload):
        self._send(status, json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, status, code, message, hint, side=None):
        self._json(status, {"ok": False, "error": {"code": code, "message": message, "hint": hint, "side": side}})

    def _guard(self, post=False):
        hosts = self.headers.get_all("Host", [])
        if hosts != [f"127.0.0.1:{self.server.server_port}"]:
            self._error(403, "HOST_REJECTED", "接続先Hostが許可されていません。", "起動時に表示された 127.0.0.1 のURLを使ってください。")
            return False
        origins = self.headers.get_all("Origin", [])
        if (post and origins != [self.server.origin]) or (origins and origins != [self.server.origin]):
            self._error(403, "ORIGIN_REJECTED", "別のWebページからの操作は受け付けません。", "起動時に表示されたURLの画面を使ってください。")
            return False
        if post:
            tokens = self.headers.get_all("X-CSRF-Token", [])
            if len(tokens) != 1 or not hmac.compare_digest(tokens[0].encode("utf-8"), self.server.csrf_token.encode("ascii")):
                self._error(403, "CSRF_REJECTED", "画面の確認情報が一致しません。", "アプリ画面を再読み込みしてから比較してください。")
                return False
        return True

    def _route(self):
        try:
            parsed = urlsplit(self.path)
        except ValueError:
            return None
        if parsed.scheme or parsed.netloc or parsed.fragment or not parsed.path.startswith("/"):
            return None
        return parsed

    def do_GET(self):
        if not self._guard():
            return
        route = self._route()
        if route is None:
            self._error(400, "INVALID_PATH", "URLの形式が違います。", "アプリのトップ画面を開いてください。")
            return
        if route.path == "/api/info" and not route.query:
            self._json(200, {"version": VERSION, "csrf_token": self.server.csrf_token,
                             "cases": [{"id": k, "label": v} for k, v in CASES.items()]})
            return
        if route.path == "/api/sample":
            try:
                query = parse_qs(route.query, strict_parsing=True, max_num_fields=2)
                if set(query) != {"case"} or len(query["case"]) != 1:
                    raise ValueError()
                self._json(200, sample_payload(query["case"][0]))
            except (ValueError, InputError):
                self._error(400, "UNKNOWN_SAMPLE", "サンプルの指定が違います。", "画面のサンプル選択を使ってください。")
            return
        if route.query:
            self._error(404, "NOT_FOUND", "ページが見つかりません。", "アプリのトップ画面を使ってください。")
            return
        if route.path in STATIC:
            relative, mime = STATIC[route.path]
            attachment = None
        elif route.path in DOWNLOADS:
            relative, mime = DOWNLOADS[route.path], "application/octet-stream"
            attachment = Path(relative).name
        else:
            self._error(404, "NOT_FOUND", "ページが見つかりません。", "アプリのトップ画面を使ってください。")
            return
        try:
            target = ROOT / relative
            if target.is_symlink() or not target.resolve().is_relative_to(ROOT):
                raise OSError()
            data = target.read_bytes()
        except OSError:
            self._error(404, "NOT_FOUND", "同梱ファイルが見つかりません。", "配布物を新しいフォルダへ展開し直してください。")
            return
        self._send(200, data, mime, attachment, static_intro=route.path == "/INTRO.html")

    def do_POST(self):
        if not self._guard(post=True):
            return
        if self.path != "/api/compare":
            self._error(404, "NOT_FOUND", "比較先URLが違います。", "アプリ画面から比較してください。")
            return
        if self.headers.get_all("Transfer-Encoding"):
            self._error(400, "TRANSFER_ENCODING_REJECTED", "分割送信には対応していません。", "アプリ画面から比較してください。")
            return
        content_types = self.headers.get_all("Content-Type", [])
        if len(content_types) != 1 or content_types[0].lower() not in ("application/json", "application/json; charset=utf-8"):
            self._error(415, "CONTENT_TYPE_REJECTED", "JSON以外の送信は受け付けません。", "アプリ画面から比較してください。")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 10:
            self._error(400, "INVALID_CONTENT_LENGTH", "送信サイズの指定が不正です。", "アプリ画面から比較してください。")
            return
        length = int(lengths[0])
        if length > MAX_BODY_BYTES:
            self._error(413, "REQUEST_TOO_LARGE", "送信全体のサイズが上限を超えています。", "JSON全体で10,000,000 bytes 以下にしてください。")
            return
        try:
            body = self.rfile.read(length)
            if len(body) != length:
                raise InputError("INCOMPLETE_BODY", "送信が途中で終了しました。", "ファイルを選び直して再度比較してください。")
            payload = strict_json(body.decode("utf-8"))
            result = compare_texts(payload)
            self._json(200, {"ok": True, "result": result, "report_html": render_report(result), "version": VERSION})
        except UnicodeError:
            self._error(400, "INVALID_UTF8", "送信内容がUTF-8ではありません。", "入力ファイルをUTF-8で保存し直してください。")
        except InputError as exc:
            self._json(400, {"ok": False, "error": exc.as_dict()})
        except (TimeoutError, OSError):
            self._error(400, "REQUEST_IO_ERROR", "入力の処理を完了できませんでした。", "ローカルの空き容量を確認し、アプリ画面からやり直してください。")


def main(argv=None):
    parser = argparse.ArgumentParser(description="ローカルβを127.0.0.1だけで起動。停止は Ctrl+C。")
    parser.add_argument("--port", type=int, default=0, help="0で空きポートを自動選択（既定）")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("port は0〜65535で指定してください。")
    try:
        server = LocalServer(args.port)
    except OSError:
        parser.exit(2, "起動できませんでした。ポートの使用状況を確認するか --port 0 を使ってください。\n")
    print(server.origin, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
