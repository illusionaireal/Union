"""Private original request and model facts in the caller's existing AU transaction."""
import copy
import hashlib
import json
import math

from .core_au_store import encoded
from ..errors import Rejected, require

MAX_EXECUTION_BYTES = 8 * 1024 * 1024
MAX_WIRE_DEPTH = 64
WORK_EXECUTION_FORMAT = 'sealed-utf8-v1'


def _validate_wire(value, depth=0):
    require(depth <= MAX_WIRE_DEPTH, "模型 wire 嵌套过深或含循环；未派发")
    if type(value) in (list, dict):
        if isinstance(value, dict):
            require(all(isinstance(key, str) for key in value), "模型 wire 只允许文本对象键")
        for item in value.values() if isinstance(value, dict) else value:
            _validate_wire(item, depth + 1)
    elif type(value) in (int, float):
        require(math.isfinite(value), "模型 wire 不支持非有限数值；未派发")
    else:
        require(value is None or isinstance(value, (str, bool)), "模型 wire 必须使用 JSON 类型")


def wire_bytes(body):
    try:
        _validate_wire(body)
        payload = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    except (ValueError, OverflowError) as error:
        raise Rejected("模型 wire 不能编码为有限 UTF-8 JSON；未派发") from error
    require(len(payload) <= MAX_EXECUTION_BYTES, "模型 wire 超过有界存储上限；未派发")
    return payload


def wire_digest(body):
    return hashlib.sha256(wire_bytes(body)).hexdigest()


class WorkExecutionStore:
    @staticmethod
    def save_loop(cx, loop, request):
        payload = encoded(request)
        cx.execute("CREATE TABLE IF NOT EXISTS work_execution_loops(command_id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        cx.execute("INSERT INTO work_execution_loops VALUES(?,?)", (request["id"], payload))
        loop["execution_sha256"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def load_loop(cx, loop):
        require(loop.get("execution_sha256"), "原循环缺少可验证命令快照；不能另起循环代替")
        require(cx.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_execution_loops'").fetchone(),
                "原循环命令快照缺失")
        row = cx.execute("SELECT payload FROM work_execution_loops WHERE command_id=?", (loop["command_id"],)).fetchone()
        require(row is not None and hashlib.sha256(row[0].encode("utf-8")).hexdigest() == loop["execution_sha256"]
                and loop["execution_sha256"] == loop["command_sha256"], "原循环命令快照摘要不匹配")
        request = json.loads(row[0])
        require(request["id"] == loop["command_id"] and request["kind"] == "run_loop", "原循环命令身份不匹配")
        return request

    @staticmethod
    def request_snapshot(step, request, plan, wire_body=None):
        """Pure actual encoding for both prefix admission and the original save."""
        if wire_body is not None:
            connection = plan["connection"]
            require(isinstance(wire_body, dict) and wire_body.get("au_id") == request["organization_id"]
                    and wire_body.get("id") == step["model_request_id"]
                    and wire_body.get("run_id") == step["model_request_id"]
                    and wire_body.get("connection_id") == connection["id"]
                    and wire_body.get("connection_revision") == connection["revision"]
                    and wire_body.get("grant_ref") == connection["grant_ref"]
                    and wire_body.get("grant_revision") == connection["grant_revision"]
                    and wire_body.get("model_id") == connection["model"]
                    and wire_body.get("messages") == plan["messages"] and wire_body.get("tools") == plan["tools"]
                    and wire_body.get("generation") == {"maxOutputTokens": connection["max_output_tokens"]},
                    "宿主模型 wire 输入与原 AU、请求、模型授权或消息快照不匹配；未派发")
        wire_payload = wire_bytes(wire_body) if wire_body is not None else None
        request_sha256 = hashlib.sha256(wire_payload).hexdigest() if wire_payload is not None else None
        value = {"request": copy.deepcopy(request), "plan": copy.deepcopy(plan),
                 "model_request_id": step["model_request_id"], "step_ref": step["step_ref"],
                 "attempt_id": step["attempt_id"], "wire_json": wire_payload.decode('utf-8') if wire_payload else None}
        payload = encoded(value)
        return payload, request_sha256, len(wire_payload or b''), len(payload.encode('utf-8'))

    @classmethod
    def save_request(cls, cx, step, request, plan, wire_body=None):
        payload, request_sha256, wire_bytes, snapshot_bytes = cls.request_snapshot(step, request, plan, wire_body)
        require(wire_bytes <= MAX_EXECUTION_BYTES, '模型 wire 超过有界存储上限；未派发')
        require(snapshot_bytes <= MAX_EXECUTION_BYTES, "原执行快照超过有界存储上限")
        cx.execute("CREATE TABLE IF NOT EXISTS work_execution_requests(step_ref TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        cx.execute("INSERT INTO work_execution_requests VALUES(?,?)", (step["step_ref"], payload))
        step["execution_sha256"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        step["request_sha256"] = request_sha256

    @staticmethod
    def _load(cx, table, step, field):
        require(step.get(field) is not None, "原执行缺少可验证私有快照；只能核对原请求，不能重派或采用")
        require(cx.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone(),
                "原执行私有快照缺失；不能重派或采用")
        row = cx.execute("SELECT payload FROM " + table + " WHERE step_ref=?", (step["step_ref"],)).fetchone()
        require(row is not None and hashlib.sha256(row[0].encode("utf-8")).hexdigest() == step[field],
                "原执行私有快照摘要已变化；不能重派或采用")
        try:
            value = json.loads(row[0])
        except (ValueError, TypeError) as error:
            raise Rejected("原执行私有快照格式无效") from error
        require(value["step_ref"] == step["step_ref"] and value["attempt_id"] == step["attempt_id"]
                and value["model_request_id"] == step["model_request_id"], "原执行私有快照身份不匹配")
        return value

    @classmethod
    def load_request(cls, cx, step):
        value = cls._load(cx, "work_execution_requests", step, "execution_sha256")
        require(hashlib.sha256(encoded(value["request"]).encode("utf-8")).hexdigest() == step["command_sha256"]
                and value["request"]["id"] == step["command_id"]
                and value["plan"]["context_scope"] == step["context_scope"]
                and value["plan"]["connection"] == step["connection"], "原执行命令或授权快照不匹配")
        if 'wire_json' in value:
            value['wire_body'] = json.loads(value['wire_json']) if value['wire_json'] is not None else None
            if value['wire_json'] is not None:
                require(hashlib.sha256(value['wire_json'].encode('utf-8')).hexdigest() == step['request_sha256'],
                        "原模型输入字节摘要不匹配")
        if value["wire_body"] is not None:
            require(value["wire_body"]["id"] == step["model_request_id"]
                    and value["wire_body"]["au_id"] == value["request"]["organization_id"],
                    "原模型输入摘要或范围不匹配")
        return value

    @classmethod
    def save_observed(cls, cx, step, message, usage, *, action_authorized=True):
        value = {"step_ref": step["step_ref"], "attempt_id": step["attempt_id"],
                 "model_request_id": step["model_request_id"], "request_sha256": step.get("request_sha256"),
                 "message": copy.deepcopy(message), "usage": copy.deepcopy(usage),
                 "action_authorized": action_authorized}
        payload = encoded(value)
        require(len(payload.encode("utf-8")) <= MAX_EXECUTION_BYTES, "完整模型观察超过有界存储上限")
        if step.get("observed_sha256"):
            require(cls.load_observed(cx, step) == value, "原完整模型观察已保存，不能覆盖")
            return
        cx.execute("CREATE TABLE IF NOT EXISTS work_execution_observations(step_ref TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        cx.execute("INSERT INTO work_execution_observations VALUES(?,?)", (step["step_ref"], payload))
        step["observed_sha256"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @classmethod
    def load_observed(cls, cx, step):
        value = cls._load(cx, "work_execution_observations", step, "observed_sha256")
        require(value["request_sha256"] == step.get("request_sha256"), "原完整模型观察的输入摘要不匹配")
        return value
