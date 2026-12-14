"""Same-origin local HTTP transport. No endpoint accepts a host path or board key."""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .console import Console
from .domain.primitives import ID, encoded
from .errors import CoreError, Rejected, require

REPO = Path(__file__).resolve().parents[1]
SPA_ROUTES = {"/", "/organizations", "/overview", "/members", "/tasks", "/artifacts",
              "/activity", "/resources", "/settings", "/models", "/gateways"}
SPA_AU_SECTIONS = {"work", "results", "attention", "resources", "governance", "improvement", "collaboration"}
STATIC_CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
GATEWAY_ADMIN = {"/api/gateway-receipts", "/api/gateway-commands"}
SUBSCRIPTION_ADMIN = {"/api/subscriptions", "/api/subscription-account", "/api/subscription-receipts", "/api/subscription-commands"}


def _is_spa_route(path):
    if path in SPA_ROUTES:
        return True
    parts = path.split("/")
    if len(parts) not in (3, 4, 5, 7) or parts[:2] != ["", "au"] or not ID.fullmatch(parts[2]):
        return False
    if len(parts) == 3:
        return True
    if len(parts) == 4:
        return parts[3] in SPA_AU_SECTIONS
    if parts[3] != "work" or not ID.fullmatch(parts[4]):
        return False
    return len(parts) == 5 or (parts[5] == "results" and bool(ID.fullmatch(parts[6])))


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, app, port=0, document=None, static_dir=None):
        self.app = app
        self._subscriptions = None
        if os.environ.get('UNION_SUBSCRIPTION_AUTH_FILE') or os.environ.get('UNION_SUBSCRIPTION_V2_AUTH_FILE'):
            self.subscriptions
        from .model_accounts import ModelAccounts
        self.model_accounts = ModelAccounts(app)
        self.static_dir = Path(static_dir or REPO / "web/console/dist").resolve()
        self.document = Path(document) if document else self.static_dir / "index.html"
        super().__init__(("127.0.0.1", port), Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.cookie_name = "union_" + hashlib.sha256(str(app.root).encode()).hexdigest()[:12]

    @property
    def subscriptions(self):
        with self.app.mutex:
            if self._subscriptions is None:
                from .legacy.subscriptions import Subscriptions
                self._subscriptions = Subscriptions(self.app)
            return self._subscriptions


class Handler(BaseHTTPRequestHandler):
    server_version = "ai-union-local"

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, *args):
        pass  # Never log launch credentials, payloads or private asset contents.

    def send(self, status, value, mime="application/json; charset=utf-8", headers=None):
        data = value if isinstance(value, bytes) else encoded(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, val in (headers or {}).items():
            self.send_header(key, val)
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            # A client timeout does not undo a committed command or justify replay.
            self.close_connection = True

    def token(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            item = cookie.get(self.server.cookie_name)
            return item.value if item else None
        except Exception:
            return None

    def transport(self, write=False):
        require(self.headers.get("Host") == urlsplit(self.server.origin).netloc, "请求主机不允许")
        require(self.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none"), "请求来源不允许")
        origin = self.headers.get("Origin")
        require(origin == self.server.origin if write else origin in (None, self.server.origin), "请求来源不允许")

    def static(self, path):
        """Only built assets and explicit SPA routes; never fall back for unknown files."""
        from urllib.parse import unquote
        # The base handler folds leading // in self.path before route selection.
        request_target = self.requestline.split()[1]
        if request_target.startswith("//") or re.search(r"%(?![0-9a-f]{2})|%2f|%5c", path, re.IGNORECASE):
            return self.send(404, {"error": "资源不存在"})
        try:
            decoded = unquote(path, errors="strict")
        except UnicodeDecodeError:
            return self.send(404, {"error": "资源不存在"})
        if any(char in decoded for char in ("\\", "\x00", "%")) or any(
                part in (".", "..") for part in decoded.split("/")):
            return self.send(404, {"error": "资源不存在"})
        if _is_spa_route(decoded):
            try:
                content = self.server.document.read_bytes()
                match = re.search(rb'<meta http-equiv="Content-Security-Policy" content="([^"]+)"', content)
                policy = match[1].decode() + "; frame-ancestors 'none'" if match else STATIC_CSP
                return self.send(200, content, "text/html; charset=utf-8", {"Content-Security-Policy": policy})
            except OSError:
                return self.send(503, {"error": "前端尚未生成；从仓库根目录运行 npm run build:console 或 npm start"})
        if not (decoded.startswith("/assets/") or decoded == "/favicon.svg"):
            return self.send(404, {"error": "资源不存在"})
        root = self.server.static_dir
        target = (root / decoded.lstrip("/")).resolve()
        mime = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".woff2": "font/woff2"}.get(target.suffix)
        if not target.is_relative_to(root) or not mime:
            return self.send(404, {"error": "资源不存在"})
        try:
            return self.send(200, target.read_bytes(), mime, {"Content-Security-Policy": STATIC_CSP})
        except OSError:
            return self.send(404, {"error": "资源不存在"})

    def handle_api(self, write=False):
        try:
            self.transport(write)
        except Rejected as error:
            if write: self.discard_body()
            return self.send(403, {"error": str(error)})
        app = self.server.app
        path = urlsplit(self.path)
        core_request = path.path.startswith('/api/v1/')
        query = parse_qs(path.query)
        if not write and not (path.path == "/api" or path.path.startswith("/api/")):
            return self.static(path.path)
        if path.path.startswith('/api/auth/'):
            return self.handle_auth(path.path, write)
        if write and path.path == "/api/session":
            try:
                require(self.headers.get("Content-Length", "0") == "0", "会话交换不接收请求体")
                token = app.exchange(self.headers.get("X-Union-Launch", ""))
                return self.send(200, app.session_info(token), headers={"Set-Cookie": f"{self.server.cookie_name}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800"})
            except Rejected as error:
                return self.send(401, {"error": str(error)})
        token = self.token()
        try:
            app.session(token)
        except Rejected as error:
            if write: self.discard_body()
            return self.send(401, {"error": str(error)} | ({"code": "not_authenticated"} if core_request or path.path == '/api/commands' else {}))
        except (OSError, sqlite3.Error):
            if write: self.discard_body()
            return self.send(503, {"error": "认证存储暂不可读取；保留请求标识后重试查询"}
                             | ({"code": "storage_unavailable"} if core_request or path.path == '/api/commands' else {}))
        try:
            if write:
                if path.path not in ("/api/commands", "/api/v1/governance/commands", "/api/v1/models/commands", "/api/v1/work/commands", "/api/gateway-commands", "/api/subscription-commands", "/api/model-account-commands"):
                    return self.send(404, {"error": "接口不存在"})
                require(self.headers.get("Content-Type", "").split(";")[0] == "application/json", "命令需要 application/json")
                length = int(self.headers.get("Content-Length", "0"))
                limit = 200000
                if path.path == '/api/v1/work/commands':
                    from .domain.materials import MAX_BYTES
                    limit += 6 * MAX_BYTES
                require(0 < length <= limit, "请求体大小不允许")
                request = json.loads(self.rfile.read(length).decode("utf-8"))
                core_request = path.path in ('/api/v1/governance/commands', '/api/v1/models/commands', '/api/v1/work/commands') or (path.path == '/api/commands' and isinstance(request, dict) and request.get('kind') == 'create_v1')
                require(length <= 200000 or (isinstance(request, dict) and request.get('kind') == 'import_material'), "请求体大小不允许")
                if not core_request:
                    require(app.session(token)["role"] == "board", "观察者不能提交操作")
                self.authorize_legacy_options(path.path, token)
                receipt = app.work.command(token, request) if path.path == '/api/v1/work/commands' else app.models.command(token, request) if path.path == '/api/v1/models/commands' else app.governance.command(token, request) if path.path == '/api/v1/governance/commands' else self.server.model_accounts.command(token, request) if path.path == '/api/model-account-commands' else self.server.subscriptions.command(token, request) if path.path == "/api/subscription-commands" else app.gateways.command(token, request) if path.path == "/api/gateway-commands" else app.command(token, request)
                return self.send(202 if receipt["status"] == "accepted" else 200, {"receipt": receipt})
            if path.path == "/api/session":
                return self.send(200, app.session_info(token))
            if path.path == '/api/v1/work':
                return self.send(200, app.work.read(token, query.get('organization_id', [None])[0]))
            if path.path == '/api/v1/work/materials':
                from .application.materials import read
                return self.send(200, read(app.work, token, query.get('organization_id', [None])[0]))
            if path.path == '/api/v1/work/inputs':
                from .application.work_inputs import read
                return self.send(200, read(app.work, token, query.get('organization_id', [None])[0],
                    query.get('work_id', [None])[0], query.get('id', [None])[0]))
            if path.path == '/api/v1/work/events':
                return self.send(200, app.work.events(token, query.get('organization_id', [None])[0],
                    query.get('work_id', [None])[0], query.get('step_ref', [None])[0], query.get('after', ['0'])[0],
                    query.get('authorization_only', ['0'])[0]))
            if path.path == '/api/v1/work/results':
                return self.send(200, app.work.result_content(token, query.get('organization_id', [None])[0],
                    query.get('id', [None])[0], query.get('work_id', [None])[0]))
            if path.path == '/api/v1/models':
                return self.send(200, app.models.read(token, query.get('organization_id', [None])[0]))
            if path.path == '/api/v1/models/events':
                return self.send(200, app.models.events(token, query.get('organization_id', [None])[0],
                    query.get('check_id', [None])[0], query.get('attempt_id', [None])[0], query.get('after', ['0'])[0]))
            if path.path == '/api/v1/models/receipts':
                return self.send(200, {"receipt": app.models.receipt(token, query.get('organization_id', [None])[0], query.get('id', [None])[0])})
            if path.path == '/api/v1/governance/receipts':
                return self.send(200, {"receipt": app.governance.receipt(token, query.get('organization_id', [None])[0], query.get('id', [None])[0])})
            if path.path.startswith('/api/v1/aus/'):
                return self.send(200, app.core_au(token, path.path.removeprefix('/api/v1/aus/'), history=True))
            if path.path == '/api/v1/receipts':
                return self.send(200, {"receipt": app.core_receipt(token, query.get('id', [None])[0])})
            org_id = query.get("organization_id", [None])[0]
            self.authorize_legacy_options(path.path, token, org_id)
            if path.path == '/api/model-service':
                return self.send(200, self.server.model_accounts.status(token))
            if path.path == '/api/model-account-models':
                return self.send(200, self.server.model_accounts.models(token, query.get('account_ref', [None])[0]))
            if path.path == '/api/model-account-receipts':
                return self.send(200, {'receipt':self.server.model_accounts.receipt(token, query.get('id', [None])[0])})
            if path.path == '/api/model-request-events':
                return self.send(200, self.server.model_accounts.events(token, org_id, query.get('run_id', [None])[0], int(query.get('after', ['0'])[0])))
            if path.path == "/api/gateways":
                return self.send(200, app.gateways.list(token, org_id))
            if path.path == "/api/gateway-receipts":
                return self.send(200, {"receipt": app.gateways.receipt(token, query.get("id", [None])[0])})
            if path.path == "/api/model-connections":
                return self.send(200, app.model_connections(token, org_id))
            if path.path == '/api/model-export':
                require(app.session(token)['role']=='board', '观察者不能导出连接')
                from .legacy.model_portability import export_connections
                return self.send(200, export_connections(app.engine(token, org_id)), headers={'Content-Disposition':'attachment; filename="union-models.json"'})
            if path.path == '/api/model-catalog':
                require(app.session(token)['role']=='board', '观察者不能配置模型')
                from .catalog import load
                catalog = load()
                return self.send(200, {'version':catalog.version, 'models':catalog.records})
            if path.path == '/api/model-costs':
                require(app.session(token)['role']=='board', '观察者不能读取成本凭证')
                from .model_billing import vouchers
                return self.send(200, {'vouchers':vouchers(app.engine(token,org_id))})
            if path.path == "/api/subscriptions":
                return self.send(200, self.server.subscriptions.status(token))
            if path.path == "/api/subscription-account":
                return self.send(200, self.server.subscriptions.catalog(token))
            if path.path == "/api/subscription-receipts":
                return self.send(200, {"receipt": self.server.subscriptions.receipt(token, query.get("id", [None])[0])})
            if path.path == "/api/snapshot":
                return self.send(200, app.observe(token, org_id, int(query.get("offset", [0])[0])))
            if path.path == "/api/receipts":
                return self.send(200, {"receipt": app.receipt(token, org_id, query.get("id", [None])[0])})
            if path.path == "/api/artifact":
                from .legacy.observation import artifact
                result = artifact(app.engine(token, org_id), query.get("id", [None])[0])
                if query.get("download") == ["1"]:
                    from urllib.parse import quote
                    return self.send(200, result["content"].encode("utf-8"), "text/plain; charset=utf-8",
                                     {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(result["name"], safe="")})
                return self.send(200, result)
            return self.send(404, {"error": "接口不存在"})
        except CoreError as error:
            return self.send(error.status, {"error": str(error), "code": error.code})
        except Rejected as error:
            return self.send(403 if "会话" in str(error) or "观察者" in str(error) else 409, {"error": str(error)})
        except (ValueError, TypeError, KeyError):
            return self.send(400, {"error": "请求格式无效"} | ({"code": "invalid_request"} if core_request or path.path == '/api/commands' else {}))
        except (OSError, sqlite3.Error):
            return self.send(503, {"error": "本地记录或资产暂不可读取；保留请求标识后重试查询"} | ({"code": "storage_unavailable"} if core_request else {}))

    def do_GET(self):
        self.handle_api()

    def authorize_legacy_options(self, path, token, org_id=None):
        app = self.server.app
        if path in SUBSCRIPTION_ADMIN:
            app.platform_session(token, '此操作需要宿主授予的平台管理员会话')
        elif path in GATEWAY_ADMIN or (path == '/api/gateways' and org_id is None):
            app.platform_session(token, '会话没有平台网关管理权限')
        elif path == '/api/gateways':
            require(app.session(token)['role'] == 'board', '观察者不能读取网关连接参数')
            app.engine(token, org_id)

    def discard_body(self):
        # Windows may reset a socket closed with unread POST data before the
        # client receives its rejection. Drain only a bounded, declared body;
        # never parse it or dispatch an unauthenticated command.
        try:
            length=int(self.headers.get('Content-Length','0'))
            if 0<length<=200000:self.rfile.read(length)
        except (ValueError,OSError): pass

    def handle_auth(self, path, write):
        app, token = self.server.app, self.token()
        try:
            if not write and path == '/api/auth/status':
                try: session = app.session(token)
                except Rejected: session = None
                configured = app.identity.configured()
                can_setup = not configured and (session is None or (session['role']=='board' and session['organizations'] is None))
                return self.send(200, {'configured': configured, 'authenticated': session is not None,
                    'can_setup': can_setup,
                    'account': session.get('account') if session else None})
            require(write, '接口不存在')
            require(self.headers.get('Content-Type','').split(';')[0]=='application/json', '需要application/json')
            length = int(self.headers.get('Content-Length', '0'))
            require(0 < length <= 4096, '请求大小无效')
            value = json.loads(self.rfile.read(length).decode('utf-8'))
            require(isinstance(value, dict), '请求格式无效')
            expected = {'/api/auth/setup': {'username','password','remember'}, '/api/auth/register': {'username','password','remember'}, '/api/auth/login': {'username','password','remember'},
                '/api/auth/recover': {'username','code','new_password'}, '/api/auth/password': {'password','new_password'}, '/api/auth/logout': set()}
            require(path in expected and set(value)==expected[path], '请求字段无效')
            if path == '/api/auth/logout':
                app.identity.logout(token)
                return self.send(200, {'ok':True}, headers={'Set-Cookie': f'{self.server.cookie_name}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'})
            if path == '/api/auth/setup': result = app.identity.setup(token, **value)
            elif path == '/api/auth/register': result = app.identity.register(**value)
            elif path == '/api/auth/login': result = app.identity.login(**value)
            elif path == '/api/auth/password': result = app.identity.change_password(token, **value)
            else: result = app.identity.recover(value['username'], value['code'], value['new_password'])
            return self.send(200, {'session': app.session_info(result['token']), 'recovery_code': result.get('recovery_code')},
                headers={'Set-Cookie': f"{self.server.cookie_name}={result['token']}; HttpOnly; SameSite=Strict; Path=/; Max-Age={result['max_age']}"})
        except Rejected as error: return self.send(401, {'error':str(error)})
        except (ValueError, TypeError, KeyError): return self.send(400, {'error':'请求格式无效'})
        except (OSError, sqlite3.Error): return self.send(503, {'error':'账号记录暂不可用'})

    def do_POST(self):
        self.handle_api(write=True)

    def do_OPTIONS(self):
        self.send(403, {"error": "不允许跨来源访问"})


def main(argv=None):
    p = argparse.ArgumentParser(description="ai-union 本地组织工作台")
    p.add_argument("--root", default=".union/console", help="私有服务目录，独立保存组织及回执")
    p.add_argument("--port", type=int, default=8766)
    p.add_argument("--fixture", default=str(REPO / "examples/fixture.json"))
    p.add_argument("--enable-codex", action="store_true", help="允许网页选择 Codex；不会自动调用")
    p.add_argument("--disable-api", action="store_true", help="禁用 API 配置和调用入口")
    p.add_argument("--enable-gateway-management", action="store_true", help="为本机发起人启动链接明确授予平台网关管理权限")
    p.add_argument("--novel-demo", action="store_true", help="创建并运行明确标识的三周期小说脚本演示，不调用真实模型")
    p.add_argument("--open", action="store_true", help="在本机浏览器打开一次性发起人会话")
    args = p.parse_args(argv)
    app = Console(args.root, json.loads(Path(args.fixture).read_text(encoding="utf-8")), args.enable_codex, enable_api=not args.disable_api)
    if args.novel_demo:
        from .legacy.novel_demo import seed
        seed(app)
    server = Server(app, args.port)
    access = {role: server.origin + "/#launch=" + app.ticket(role, platform_admin=args.enable_gateway_management and role == "board") for role in ("board", "observer")}
    path = app.root / "local-access.json"
    fd = os.open(path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(encoded(access))
    print(f"工作台：{server.origin}；本机一次性会话链接（10 分钟有效）保存在 {path}", flush=True)
    if args.open:
        webbrowser.open(access["board"])
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        app.close()


if __name__ == "__main__":
    main()
