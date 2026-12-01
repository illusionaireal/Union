"""Shared value validation and encoding, independent of storage and executors."""
import ipaddress
import json
import re
import uuid
from datetime import datetime, timezone

from ..errors import Rejected, require

ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")


def model_name(value):
    if value is None or value == "":
        return None
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", value) is not None,
            "模型名称需为 1–128 位字母、数字或 . _ : / -，且以字母或数字开头；留空使用 CLI 默认")
    return value


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def now():
    return datetime.now(timezone.utc).isoformat()


def uid(prefix):
    return prefix + "-" + uuid.uuid4().hex


def instant(value):
    try:
        instant_value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(instant_value.tzinfo is not None, "复查时间必须包含时区")
        return instant_value.astimezone(timezone.utc)
    except (TypeError, AttributeError, ValueError) as error:
        raise Rejected("无效的带时区时间") from error


def identifier(value):
    require(isinstance(value, str) and bool(ID.fullmatch(value)), "无效对象标识")
    return value


def is_loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def strict_json(value):
    def pairs(items):
        result = {}
        for key, field in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = field
        return result

    def constant(_):
        raise ValueError("nonfinite JSON")

    return json.loads(value, object_pairs_hook=pairs, parse_constant=constant)
