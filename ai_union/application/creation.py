"""One durable creation workflow; profile selects an explicit storage contract."""
import json
import sqlite3
from contextlib import contextmanager, ExitStack

from ..adapters.au_catalog import allocated_directory, read_au
from ..adapters.core_au_store import CoreAUStore
from ..adapters.creation_catalog import CreationCatalog
from ..domain.creation import valid_principal
from ..domain.primitives import encoded, identifier, now
from ..errors import CoreError, Rejected, require

RESOLUTION_INCOMPATIBLE = "AU 目录与目录记录无法一致解析；请保留原记录并在宿主核对"


class CreationService:
    def __init__(self, app):
        self.app = app
        self.catalog = CreationCatalog(app)
        self.core = CoreAUStore()

    @staticmethod
    def principal(session):
        if not valid_principal(session.get("principal_id")) or not session.get("account"):
            raise CoreError("not_authorized")
        return session["principal_id"]

    def create_v1(self, token, session, request):
        self.principal(session)
        try:
            require(set(request) == {"id", "organization_id", "base_version", "kind", "data"}, "无效命令字段")
            identifier(request["id"])
            require(request["organization_id"] is None and request["base_version"] is None, "创建不应引用已有组织版本")
            require(isinstance(request["data"], dict) and len(encoded(request)) <= 200000, "命令数据无效或过大")
        except (Rejected, ValueError, TypeError, KeyError) as error:
            raise CoreError("invalid_request", str(error)) from error
        receipt = {key: request[key] for key in ("id", "organization_id", "base_version", "kind")}
        receipt.update(actor=session["actor"], created_at=now(), status="accepted", message="创建已受理，保留原请求标识")
        return self.create(request, receipt, authorize=lambda cx: self.app.identity.principal_in(cx, token))

    def create(self, request, receipt, authorize=None):
        require(request["organization_id"] is None and request["base_version"] is None, "创建不应引用已有组织版本")
        profile = "core_v1" if request["kind"] == "create_v1" else "legacy_v0"
        with self.app.mutex:
            intent, allocated = self.catalog.allocate(request, receipt, profile, authorize)
            receipt = json.loads(intent["receipt"])
            if not allocated:
                return receipt
            try:
                store = self.core
                if profile == "legacy_v0":
                    from ..adapters.legacy_au_store import LegacyAUStore
                    store = LegacyAUStore()
                directory = allocated_directory(self.app.root, intent["folder"])
                state = store.create(directory, request["data"], au_id=intent["allocated_au_id"],
                                     principal=intent["creator_principal_id"], request_id=request["id"], created_at=receipt["created_at"])
                receipt.update(organization_id=state["id"], status="succeeded",
                               message="AU已准备；治理根已绑定，自主行动尚未启用" if profile == "core_v1" else "组织已创建并采用章程；尚未启动执行")
                self.catalog.register(intent, receipt)
            except (Rejected, KeyError, TypeError) as error:
                receipt.update(status="rejected", message=str(error) if isinstance(error, Rejected) else "创建字段类型不正确")
                self.catalog.save_receipt(intent, receipt)
            except (OSError, sqlite3.Error):
                receipt.update(status="unknown", message="创建存储过程未确认；保留分配目录与原请求，请在宿主核对")
                self.catalog.save_receipt(intent, receipt)
            return receipt

    def read(self, session, au_id, *, history=False):
        with self.read_snapshot(session, au_id, history=history) as (_, value, _):
            return value

    @contextmanager
    def read_snapshot(self, session, au_id, *, history=False):
        principal = self.principal(session)
        try:
            identifier(au_id)
        except Rejected as error:
            raise CoreError("invalid_request", str(error)) from error
        entry, intent = self.catalog.located_entry(au_id)
        with ExitStack() as stack:
            try:
                cx, _, profile, result = stack.enter_context(
                    read_au(self.app.root, entry, creation=intent, history=history))
                require(profile == "core_v1", "AU profile 不兼容")
            except CoreError:
                raise
            except Rejected as error:
                raise CoreError("incompatible_state", RESOLUTION_INCOMPATIBLE) from error
            yield cx, self.app.governance.project(result, principal), principal
