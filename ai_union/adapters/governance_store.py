"""One AU transaction for effective governance, immutable origins and receipts."""
from contextlib import closing, contextmanager
import hashlib
import json
import sqlite3

from .core_au_store import encoded
from .material_store import MaterialStore
from .model_access_store import ModelAccessStore
from ..domain import governance as rules
from ..domain import responsibility
from ..domain import work as work_rules
from ..errors import CoreError, require

EVENT_FIELDS = ("version", "command_id", "principal_id", "kind", "reason", "created_at", "prior_policy_version", "command_hash", "previous_hash", "hash", "snapshot")
COMMAND_FIELDS = ("id", "principal_id", "payload", "receipt", "hash")


def digest(value):
    return hashlib.sha256(encoded(value).encode("utf-8")).hexdigest()


def origin_in(cx):
    row = cx.execute("SELECT o.state,o.charter FROM governance_origin o JOIN charters c ON c.version=1 AND c.data=o.charter WHERE o.id=1").fetchone()
    require(row is not None, "缺少原创建快照或原章程发生改变")
    return list(row)


def commands_in(cx, au_id, request_id=None):
    query = "SELECT id,principal_id,payload,receipt,hash FROM governance_commands"
    rows = cx.execute(query) if request_id is None else cx.execute(query + " WHERE id=?", (request_id,))
    records = {}
    try:
        for raw in rows:
            row = dict(zip(COMMAND_FIELDS, raw))
            require(row.pop("hash") == digest(row), "原治理请求或回执完整性校验失败")
            request, receipt = json.loads(row["payload"]), json.loads(row["receipt"])
            require(request["id"] == receipt["id"] == row["id"] and request["organization_id"] == receipt["organization_id"] == au_id
                    and receipt["actor_principal_id"] == row["principal_id"] and request["kind"] == receipt["kind"]
                    and request["base_version"] == receipt["base_version"], "原治理请求、主体或回执不一致")
            records[row["id"]] = row | {"hash": raw[-1], "request": request, "value": receipt}
    except (ValueError, KeyError, TypeError) as error:
        raise CoreError("incompatible_state", "原治理请求或回执完整性校验失败") from error
    return records


def command_in(cx, au_id, request_id):
    return commands_in(cx, au_id, request_id).get(request_id)


def sealed_observation_usage(cx, step):
    """Load the sealed observation and project its usage to the step's counters.

    The payload is read through the validated WorkExecutionStore loader with the current step
    (which carries observed_sha256), so a changed payload digest, a changed request digest or a
    changed identity is rejected instead of trusted."""
    table = cx.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_execution_observations'").fetchone()
    if table is None:
        return None, False
    row = cx.execute("SELECT 1 FROM work_execution_observations WHERE step_ref=?", (step['step_ref'],)).fetchone()
    if row is None:
        return None, False
    from .work_execution_store import WorkExecutionStore
    usage = WorkExecutionStore.load_observed(cx, step).get('usage')
    if isinstance(usage, dict):
        usage = {key: usage[key] for key in ('input_tokens', 'output_tokens')
                 if type(usage.get(key)) is int and usage[key] >= 0}
    return usage, True


def merge_observed_usage(earlier, step, sealed_usage=None, observation_present=False):
    """Fill the adopted step from a later observation without letting the current record
    decide a usage it never sealed. The sealed observation stays authoritative:
    an adopted usage is never overwritten, a step without one takes the sealed usage, and a
    current usage that has no sealed observation behind it is refused."""
    sealed = earlier.get('usage')
    earlier.update(dispatch_phase='observed', adoption_pending=True)
    if sealed is not None:
        return
    current = step.get('usage')
    if observation_present:
        require(sealed_usage == current, "原观察用量与持久记录不一致")
        earlier['usage'] = sealed_usage
        return
    require(current is None, "缺少原始观察记录，不能凭当前用量推进审计")


def verify_integrity(cx, state, origin, charter):
    responsibility.validate_state(state)
    work_rules.validate_state(state)
    MaterialStore.validate(cx, state)
    if state["schema_version"] in (3, 4, 5, 6, 7):
        ModelAccessStore.validate(cx, state)
    records = commands_in(cx, state["id"])
    charters = {row[0]: json.loads(row[1]) for row in cx.execute("SELECT version,data FROM charters")}
    previous = digest(origin_in(cx))
    last = None
    for version, raw in enumerate(cx.execute("SELECT " + ",".join(EVENT_FIELDS) + " FROM governance_events ORDER BY version"), 1):
        event = dict(zip(EVENT_FIELDS, raw))
        require(event["version"] == version and event["previous_hash"] == previous
                and event["hash"] == digest({key: value for key, value in event.items() if key != "hash"}), "治理审计完整性校验失败")
        command = records.get(event["command_id"])
        require(command is not None and command["principal_id"] == event["principal_id"]
                and command["hash"] == event["command_hash"], "治理采用缺少原请求或原回执")
        request, receipt = command["request"], command["value"]
        require(request["kind"] == event["kind"] and request["base_version"] == version - 1
                and (receipt["status"] == "succeeded" or (request["kind"], receipt["status"], receipt.get("effect")) == ("submit_local_result", "rejected", "evidence_only"))
                and receipt["version"] == version, "治理回执与有效状态不一致")
        last = json.loads(event["snapshot"])
        require(last["state"]["version"] == version and last["state"]["governance_root"] == origin["governance_root"], "治理历史身份不连续")
        require(last["charter"] == charters.get(last["state"]["charter_version"]), "历史有效章程与采用依据不一致")
        previous = event["hash"]
    require(last and last['state']['version'] == state['version'] and last['charter'] == charter
            and len(charters) == state['charter_version'], "治理审计或章程版本不连续")
    adopted = last['state']
    original_works = work_rules.records(adopted)['works']
    for work_id, work in work_rules.records(state)['works'].items():
        original = original_works.get(work_id, {})
        observed = set()
        for step, earlier in zip(work.get('steps', []), original.get('steps', [])):
            if not earlier.get('execution_sha256') or earlier.get('observed_sha256'):
                continue
            phase = step.get('dispatch_phase')
            if earlier['status'] in ('reserved', 'unknown') and earlier.get('dispatch_phase') in ('prepared', 'dispatching', 'observed'):
                if phase == 'dispatching' and earlier['dispatch_phase'] == 'prepared':
                    earlier['dispatch_phase'] = phase
                elif phase == 'observed' and step.get('observed_sha256'):
                    merge_observed_usage(earlier, step, *sealed_observation_usage(cx, step))
                    observed.update((input_id, earlier['step_ref']) for input_id in earlier.get('input_refs', []))
            if step.get('observed_sha256'):
                earlier['observed_sha256'] = step['observed_sha256']
        for item, earlier in zip(work.get('inputs', []), original.get('inputs', [])):
            for attachment, saved in zip(item['attachments'], earlier['attachments']):
                if (earlier['id'], saved['step_ref']) in observed and 'observed_at' not in saved and 'observed_at' in attachment:
                    saved['observed_at'] = attachment['observed_at']
                    if earlier['status'] != 'consumed':
                        earlier.update(status='observed', observed_step_ref=saved['step_ref'])
    require(adopted == state, "当前治理记录与最后有效采用不一致")


class GovernanceStore:
    @staticmethod
    def has_commands(cx):
        return cx.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='governance_commands'").fetchone() is not None

    def ensure_commands(self, cx):
        cx.execute("CREATE TABLE IF NOT EXISTS governance_commands(id TEXT PRIMARY KEY, principal_id TEXT NOT NULL, payload TEXT NOT NULL, receipt TEXT NOT NULL, hash TEXT NOT NULL)")

    @contextmanager
    def transaction(self, directory):
        with closing(sqlite3.connect((directory / "state.sqlite3").as_uri() + "?mode=rw", uri=True, timeout=10)) as cx, cx:
            cx.row_factory = sqlite3.Row
            cx.execute("BEGIN IMMEDIATE")
            yield cx

    def record_delivery(self, directory, request_id, principal, observation):
        with self.transaction(directory) as cx:
            au_id = json.loads(cx.execute("SELECT data FROM state WHERE id=1").fetchone()[0])["id"]
            return self.receipt_in(cx, au_id, request_id, principal, observation)

    @staticmethod
    def delivery_receipt_in(cx, receipt, observation=None):
        table = cx.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='delivery_observations'").fetchone()
        row = cx.execute("SELECT id,principal_id,observed,hash FROM delivery_observations WHERE id=?", (receipt['id'],)).fetchone() if table else None
        if row is None and observation is None:
            return receipt
        record = dict(zip(('id', 'principal_id', 'observed'), row[:3])) if row else {
            'id': receipt['id'], 'principal_id': receipt['actor_principal_id'], 'observed': encoded(observation)}
        require(not row or row[3] == digest(record), "原取消送达观察完整性校验失败")
        require(record['principal_id'] == receipt['actor_principal_id'] and receipt['kind'] == 'cancel_step'
                and receipt['status'] == 'succeeded' and receipt.get('model_request_id')
                and receipt.get('cancel_accepted') is None, "原取消送达观察与命令或主体不一致")
        try:
            value = json.loads(record['observed']) if row else observation
        except ValueError as error:
            raise CoreError('incompatible_state', '原取消送达观察格式无效') from error
        require(isinstance(value, dict) and set(value) == {'cancel_accepted', 'message'}
                and type(value['cancel_accepted']) is bool and isinstance(value['message'], str), "原取消送达观察格式无效")
        require(observation is None or observation == value, "原取消送达观察已保存，不能覆盖")
        if row is None:
            cx.execute("CREATE TABLE IF NOT EXISTS delivery_observations(id TEXT PRIMARY KEY, principal_id TEXT NOT NULL, observed TEXT NOT NULL, hash TEXT NOT NULL)")
            cx.execute("INSERT INTO delivery_observations VALUES(?,?,?,?)", (*record.values(), digest(record)))
        return receipt | value | {'delivery': value}

    def initialize(self, cx):
        cx.execute("CREATE TABLE governance_origin(id INTEGER PRIMARY KEY CHECK(id=1), state TEXT NOT NULL, charter TEXT NOT NULL)")
        cx.execute("CREATE TABLE governance_events(version INTEGER PRIMARY KEY, command_id TEXT NOT NULL UNIQUE, principal_id TEXT NOT NULL, kind TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL, prior_policy_version INTEGER NOT NULL, command_hash TEXT NOT NULL, previous_hash TEXT NOT NULL, hash TEXT NOT NULL, snapshot TEXT NOT NULL)")
        cx.execute("INSERT INTO governance_origin SELECT 1,s.data,c.data FROM state s JOIN charters c ON c.version=1 WHERE s.id=1")

    def existing(self, cx, request, principal):
        row = self.lookup(cx, request['organization_id'], request['id'], principal)
        if row is None:
            self.check_pending_identity(cx, request, principal)
        elif row['payload'] != encoded(request):
            raise CoreError("id_conflict", "请求标识已用于不同参数；请查询原回执")
        return self.delivery_receipt_in(cx, row['value']) if row else None

    def check_pending_identity(self, cx, request, principal):
        state = json.loads(cx.execute("SELECT data FROM state WHERE id=1").fetchone()[0])
        for work in work_rules.records(state)["works"].values():
            for step in (item for item in (*work.get('steps', ()), *work.get('loops', ())) if item.get('command_id') == request['id']):
                if step["principal_id"] != principal:
                    raise CoreError("not_authorized")
                if step["command_sha256"] != digest(request):
                    raise CoreError("id_conflict", "请求标识已用于未决模型调用；请查询原记录")

    def save(self, cx, state, charter, request, receipt, prior_policy, *, changed=False):
        self.check_pending_identity(cx, request, receipt["actor_principal_id"])
        command = {"id": request["id"], "principal_id": receipt["actor_principal_id"], "payload": encoded(request), "receipt": encoded(receipt)}
        command_hash = digest(command)
        cx.execute("INSERT INTO governance_commands VALUES(?,?,?,?,?)", (*command.values(), command_hash))
        if not changed:
            return
        origin = origin_in(cx)
        rules.validate_state(state, json.loads(origin[0]), charter)
        responsibility.validate_state(state)
        work_rules.validate_state(state)
        previous = cx.execute("SELECT hash FROM governance_events ORDER BY version DESC LIMIT 1").fetchone()
        event = {"version": state["version"], "command_id": request["id"], "principal_id": receipt["actor_principal_id"],
                 "kind": request["kind"], "reason": request["data"].get("reason", ""), "created_at": receipt["created_at"],
                 "prior_policy_version": prior_policy, "command_hash": command_hash, "previous_hash": previous[0] if previous else digest(origin),
                 "snapshot": encoded({"state": state, "charter": charter})}
        cx.execute("INSERT INTO governance_events VALUES(?,?,?,?,?,?,?,?,?,?,?)", (*(event[key] for key in EVENT_FIELDS[:9]), digest(event), event['snapshot']))
        cx.execute("INSERT INTO charters VALUES(?,?) ON CONFLICT(version) DO NOTHING", (state["charter_version"], encoded(charter)))
        cx.execute("UPDATE state SET data=? WHERE id=1", (encoded(state),))

    def receipt_in(self, cx, au_id, request_id, principal, observation=None):
        row = self.lookup(cx, au_id, request_id, principal)
        if row is None:
            raise CoreError("not_authorized")
        return self.delivery_receipt_in(cx, row['value'], observation)

    def lookup(self, cx, au_id, request_id, principal):
        row = command_in(cx, au_id, request_id) if self.has_commands(cx) else None
        if row and row['principal_id'] != principal:
            raise CoreError('not_authorized')
        return row
