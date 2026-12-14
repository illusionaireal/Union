"""Host-authenticated model service client. A reserved run is sent at most once.

The organization owns budgets and tools; modeld only produces inference results.
Credentials and routing remain in the host's separate authentication runtime.
"""
from __future__ import annotations

import copy
import http.client
import json
import os
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from .domain.creation import text
from .domain.primitives import encoded, identifier, model_name
from .errors import require
from .model_diagnostics import safe_code


def validate_service_config(config):
    fields = {'version', 'backend', 'name', 'model', 'grant_ref', 'grant_revision', 'max_output_tokens', 'deadlines', 'enabled'}
    require(fields <= set(config) <= fields | {'billing'}, '托管模型配置字段无效')
    require(type(config['version']) is int and config['version'] == 2 and config['backend'] == 'modeld', '托管模型版本无效')
    text(config['name'], '连接名称', 100)
    require(model_name(config['model']) is not None, '必须指定模型')
    require(type(config['enabled']) is bool, '启用状态无效')
    if config['grant_ref'] is None:
        require(config['grant_revision'] is None and config['enabled'] is False, '尚未授权的导入连接必须停用')
    else:
        identifier(config['grant_ref'])
        require(type(config['grant_revision']) is int and config['grant_revision'] >= 1, '授权版本无效')
    require(type(config['max_output_tokens']) is int and 1 <= config['max_output_tokens'] <= 32768, '输出上限必须为1–32768')
    deadlines = config['deadlines']
    require(type(deadlines) is dict and set(deadlines) == {'first_event_ms', 'idle_ms', 'task_ms'}, '超时配置无效')
    for field, value in deadlines.items():
        require(field == 'task_ms' and value is None or type(value) is int and 1000 <= value <= 3600000, '超时配置无效')
    if 'billing' in config:
        from .model_billing import validate_billing
        validate_billing(config['billing'])
    return copy.deepcopy(config)


class ServiceError(Exception):
    def __init__(self, code, status=None):
        self.code, self.status = code, status
        super().__init__(code)


class ModelServiceClient:
    def __init__(self, config_file=None):
        path = Path(config_file or os.environ.get('UNION_MODELD_CONFIG', ''))
        require(path.is_file() and not path.is_symlink(), '模型服务宿主配置尚未就绪')
        if os.name != 'nt':
            require(path.stat().st_mode & 0o077 == 0, '模型服务宿主配置须为0600')
        config = json.loads(path.read_text(encoding='utf-8'))
        parts = urlsplit(config['origin'])
        require(parts.scheme == 'http' and parts.hostname in ('127.0.0.1', '::1') and
                parts.path in ('', '/') and not parts.query and not parts.fragment and not parts.username,
                '模型服务必须使用宿主配置的回环地址')
        self.parts = parts
        self.origin = config['origin'].rstrip('/')
        self.tokens = {}
        for role in ('admin', 'worker'):
            token_file = Path(config[role + '_token_file'])
            if not token_file.is_absolute():
                token_file = path.parent / token_file
            require(token_file.is_file() and not token_file.is_symlink(), '模型服务凭据文件无效')
            if os.name != 'nt':
                require(token_file.stat().st_mode & 0o077 == 0, '模型服务凭据须为0600')
            token = token_file.read_text(encoding='utf-8').strip()
            require(32 <= len(token) <= 256 and token.isascii() and all(ord(c) > 32 for c in token), '模型服务凭据格式无效')
            self.tokens[role] = token
        require(self.tokens['admin'] != self.tokens['worker'], '模型服务管理与执行凭据必须分离')

    def call(self, method, path, body=None, *, admin=False, timeout=10, wire_payload=None):
        connection = http.client.HTTPConnection(self.parts.hostname, self.parts.port, timeout=timeout)
        try:
            payload = wire_payload if wire_payload is not None else None if body is None else encoded(body).encode('utf-8')
            headers = {'Authorization': 'Bearer ' + self.tokens['admin' if admin else 'worker'], 'Content-Type': 'application/json'}
            connection.request(method, path, payload, headers)
            response = connection.getresponse()
            data = response.read(16 * 1024 * 1024 + 1)
            if len(data) > 16 * 1024 * 1024:
                raise ServiceError('model_service_response_too_large')
            if response.status >= 300:
                # Never forward upstream diagnostics/headers which may contain authentication material.
                try:
                    rejected = json.loads(data)
                    code = safe_code(rejected.get('error') if isinstance(rejected, dict) else None, 'model_service_rejected')
                except (json.JSONDecodeError, UnicodeDecodeError):
                    code = 'model_service_rejected'
                raise ServiceError(code, response.status)
            return json.loads(data)
        except (OSError, http.client.HTTPException, json.JSONDecodeError):
            raise ServiceError('model_service_unavailable') from None
        finally:
            connection.close()

    def runtime(self):
        result = self.call('GET', '/v1/runtime')
        require(result.get('protocol_version') == 1, '模型服务协议版本不兼容')
        return result

    def request(self, request_id, au_id):
        identifier(request_id); identifier(au_id)
        return self.call('GET', '/v1/requests/' + request_id + '?' + urlencode({'au_id': au_id}))

    def events(self, request_id, au_id, after=0):
        identifier(request_id); identifier(au_id)
        return self.call('GET', '/v1/requests/' + request_id + '/events?' + urlencode({'au_id': au_id, 'after': after}))
