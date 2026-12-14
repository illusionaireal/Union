"""Host model channel for one V1 work step: one step -> one persistent modeld request.

The protocol mirrors the legacy `ModelServiceTransport.chat` exactly (see
`ai_union/model_service.py`): create the request, poll the request and its
events, and read `result.message` / `result.usage` once the state is completed.

Failure contract used by the work runtime:

- `Rejected` means the request was definitely **not** executed (a 4xx/422 answer or
  a rejected payload), so no step fact may be invented.
- `UnadoptableWorkResult` carries private completed observations and counted
  usage. Revocation prevents disclosure/adoption/tools, not evidence retention.
- Other post-dispatch errors mean the outcome needs reconciliation; they must
  never be reported as a definite refusal or proof of no execution.
"""
import copy
import hashlib
import time
from contextlib import nullcontext

from .adapters.work_execution_store import wire_bytes
from .errors import Rejected, require
from .model_service import ServiceError

TERMINAL = ("completed", "failed", "interrupted")
DEFINITE = (400, 401, 403, 404, 405, 413, 422)


def _counted_usage(usage):
    return {key: usage[key] for key in ("input_tokens", "output_tokens")
            if type(usage.get(key)) is int and usage[key] >= 0}


class UnadoptableWorkResult(ServiceError):
    """A scoped, completed request whose result cannot authorize more actions."""
    def __init__(self, request_id, usage, *, observed_message=None):
        super().__init__("模型调用已完成，但当前授权已失效；仅保留执行与用量，不能采用结果")
        self.request_id = request_id
        self.usage = _counted_usage(usage)
        self.observed_message = copy.deepcopy(observed_message)
        self.observed_usage = copy.deepcopy(usage)


class ModeldWorkTransport:
    def __init__(self, client, au_id, connection, *, timeout_seconds=60, poll_seconds=0.2,
                 sleep=time.sleep, clock=time.monotonic):
        self.client = client
        self.au_id = au_id
        self.connection = connection
        self.timeout_seconds = timeout_seconds
        self.poll_seconds = poll_seconds
        self.sleep = sleep
        self.clock = clock

    def body(self, package, messages, tools):
        deadline = min(int(self.connection.get("task_ms") or self.timeout_seconds * 1000),
                       self.timeout_seconds * 1000)
        return {"id": self._request_id(package), "run_id": self._request_id(package), "au_id": self.au_id,
                "connection_id": self.connection["id"], "connection_revision": self.connection["revision"],
                "grant_ref": self.connection["grant_ref"], "grant_revision": self.connection["grant_revision"],
                "model_id": self.connection["model"], "messages": copy.deepcopy(messages),
                "tools": copy.deepcopy(tools),
                "generation": {"maxOutputTokens": self.connection["max_output_tokens"]},
                "deadlines": {"first_event_ms": 180000, "idle_ms": 120000, "task_ms": deadline}}

    @staticmethod
    def _request_id(package):
        value = str(package["run_id"]).replace("#", "-")
        require(all(character.isalnum() or character in "-_" for character in value),
                "步进标识不能用于模型请求")
        return value

    def chat(self, package, messages, tools):
        return self.chat_body(self.body(package, messages, tools))

    def chat_body(self, body, *, post_guard=nullcontext, wire_json=None, request_sha256=None):
        """Send exact saved wire input after final admission; network waits hold no lock."""
        request_id = body["id"]
        wire = wire_json.encode('utf-8') if wire_json is not None else None
        if wire is None and request_sha256 is None:
            wire = wire_bytes(body)
        expected_digest = request_sha256 if wire is None else hashlib.sha256(wire).hexdigest()
        options = {'wire_payload': wire} if wire is not None else {}
        path = '/v1/wire-requests' if wire is not None else '/v1/requests'
        try:
            with post_guard():
                self.client.call('POST', path, body, **options)
        except ServiceError as error:
            if wire is not None and error.status == 404:
                raise Rejected('模型服务不支持原始字节请求；本轮未执行，请先升级模型服务') from None
            if error.status in DEFINITE:
                raise Rejected("模型服务拒绝本次请求；本轮未执行，未产生步进事实") from None
            raise
        started = self.clock()
        after = 0
        while True:
            if self.clock() - started > self.timeout_seconds + 15:
                raise ServiceError("work_step_wait_expired")
            remote = self.client.request(request_id, self.au_id)
            if remote.get("id") != request_id or remote.get("au_id") != self.au_id:
                raise ServiceError("模型服务回执范围不匹配；原调用待核对")
            if remote.get("request_digest") != expected_digest:
                raise ServiceError("模型服务原输入摘要不匹配；原调用待核对")
            events = self.client.events(request_id, self.au_id, after).get("events", [])
            for event in events:
                if (event.get("request_id") != request_id or type(event.get("seq")) is not int
                        or event["seq"] <= after):
                    raise ServiceError("模型流事件标识或顺序不匹配；原调用待核对")
                after = event["seq"]
            if remote["state"] in TERMINAL and len(events) < 500:
                break
            self.sleep(self.poll_seconds)
        observed = self.observation(remote)
        if observed is None:
            raise ServiceError("work_step_" + str(remote["state"]))
        if not observed['action_authorized']:
            raise UnadoptableWorkResult(request_id, observed['usage'], observed_message=observed['message'])
        return observed['message'], observed['usage']

    @staticmethod
    def observation(remote):
        result = remote.get("result")
        state = remote.get('state')
        if state != 'completed' and not (state == 'interrupted' and isinstance(result, dict)):
            return None
        if not isinstance(result, dict) or not isinstance(result.get("message"), dict):
            raise ServiceError("模型服务缺少完整结果；原调用待核对")
        usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        if state == 'interrupted' and not _counted_usage(usage):
            return None
        if type(remote.get("action_authorized")) is not bool:
            raise ServiceError("模型服务没有明确原请求的当前行动授权；原调用待核对")
        return {'message': copy.deepcopy(result['message']), 'usage': copy.deepcopy(usage),
                'action_authorized': state == 'completed' and remote['action_authorized']}

    def lookup(self, request_id, request_digest=None):
        """Get usage from the original request without adopting its result."""
        remote = self.client.request(request_id, self.au_id)
        if remote.get("id") != request_id or remote.get("au_id") != self.au_id:
            raise ServiceError("模型服务回执范围不匹配；原调用待核对")
        if request_digest is not None and remote.get("request_digest") != request_digest:
            raise ServiceError("原模型请求输入摘要不匹配；保留预约")
        state = remote.get("state")
        if state != "completed" and not (state == "interrupted" and request_digest):
            return None
        result = remote.get("result")
        usage = result.get("usage") if isinstance(result, dict) else None
        usage = dict(usage) if isinstance(usage, dict) else {}
        return usage if state == "completed" else _counted_usage(usage) or None

    def lookup_result(self, request_id, request_digest):
        """Read the original full result only after exact scope and wire digest checks."""
        remote = self.client.request(request_id, self.au_id)
        if (remote.get("id") != request_id or remote.get("au_id") != self.au_id
                or not isinstance(request_digest, str) or remote.get("request_digest") != request_digest):
            raise ServiceError("原模型请求范围或输入摘要不匹配；保留预约")
        return self.observation(remote)

    def current_authorized(self, request_id, request_digest):
        """Original-request GET checks live grant/connection; discard its result body."""
        remote = self.client.request(request_id, self.au_id)
        if (remote.get("id") != request_id or remote.get("au_id") != self.au_id
                or not isinstance(request_digest, str) or remote.get("request_digest") != request_digest
                or type(remote.get("action_authorized")) is not bool):
            raise ServiceError("原模型请求的当前授权、范围或输入摘要未确认；保留预约")
        return remote["action_authorized"]


def modeld_factory(config_file=None, *, timeout_seconds=60):
    """Host wiring: build the channel from the host-private modeld configuration."""
    def build(au_id, connection):
        from .model_service import ModelServiceClient
        require(isinstance(connection, dict), "该工作没有可用的模型连接")
        return ModeldWorkTransport(ModelServiceClient(config_file), au_id, connection,
                                   timeout_seconds=timeout_seconds)
    return build
