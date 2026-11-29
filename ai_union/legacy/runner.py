"""Bounded event-driven dispatcher. No fixed CEO or content production pipeline."""
import time
from contextlib import contextmanager

from .engine import Rejected
from .executor import ExecutionFailure
from ..locking import file_lock
from .activity import activity
from ..failures import issue, public_failure, runtime_failure


@contextmanager
def exclusive(engine):
    # A retained handle may outlive a profile change. Validate before even
    # creating the runner lock or activity files.
    with engine.read_transaction():
        pass
    # A read-only liveness probe briefly acquires/releases the same OS lock.
    # Wait only for lock acquisition, before mutating state or sending requests.
    deadline=time.monotonic()+0.15
    while True:
        guard = file_lock(engine.root / "runner.lock")
        try:
            guard.__enter__()
            break
        except OSError as error:
            if time.monotonic()>=deadline:
                raise Rejected("此组织已有运行进程；不能并行启动第二个派发器") from error
            time.sleep(0.01)
    try:
        yield
    finally:
        guard.__exit__(None, None, None)


def reserved_calls(engine):
    with engine.read_transaction() as cx:
        return engine._budget(cx,engine._state(cx))['calls_reserved']


def step(engine, executor, attempt_limit=None):
    if engine.paused():
        return {"action": "paused", "reason": "派发已暂停"}
    engine.wake_due()
    ready = engine.ready_work()
    state = engine.state()
    if any(r["status"] in ("unknown", "running") for r in engine.runs()):
        return {"action": "blocked", "reason": "未知或在途执行需要核对"}
    company = state.get("company")
    awaiting_review = company and len(company["chapters"]) > len(company["reviews"])
    if state["phase"] != "bootstrap" and not ready and not engine.events(True) and not awaiting_review:
        return {"action": "wait", "reason": "没有待办或新事件", "next_review_at": engine.status()["next_review_at"]}
    if company and len(company["reviews"]) >= company["target_cycles"]:
        return {"action": "wait", "reason": "三个经营周期已完成，等待董事会验收"}
    if awaiting_review:
        ready = []  # Feedback must be decided on before pre-planned work is dispatched.
    kind='work' if ready and state['phase']!='bootstrap' else 'decision'
    with engine.transaction():
        if hasattr(executor, 'prepare'):
            position_id=state['work'][ready[0]]['position_id'] if kind=='work' else (state.get('policy') or {}).get('decision_position_id')
            executor.prepare(kind, position_id)
        if attempt_limit is not None and hasattr(executor,'set_attempt_budget'): executor.set_attempt_budget(attempt_limit)
        metadata = {"execution": executor.metadata} if hasattr(executor, "metadata") else {}
        package = engine.begin_work(ready[0], executor.name, **metadata) if kind=='work' else engine.begin_decision(executor.name, **metadata)
    usage = {}
    try:
        result, usage = executor.execute(package)
        if result.get("_harness_progress"):
            engine.finish_progress(package["run_id"], usage)
            if hasattr(executor, "continued"):
                executor.continued()
            return {"action": "correction" if result.get("correction") else "progress", "run_id": package["run_id"], "work_id": package.get("work_id"), "executor": executor.name,
                    **({"failure": result["failure"]} if result.get("failure") else {})}
        if package["kind"] == "decision":
            engine.finish_decision(package["run_id"], result, usage)
        else:
            engine.finish_work(package["run_id"], result, usage)
        if hasattr(executor, "accepted"):
            executor.accepted()
        return {"action": package["kind"], "run_id": package["run_id"], "work_id": package.get("work_id"), "executor": executor.name}
    except (ExecutionFailure, Rejected, OSError, ValueError) as e:
        failure = public_failure(getattr(e, "failure", None)) or (runtime_failure(e) if isinstance(e, Rejected) else issue("execution_unknown" if getattr(e, "unknown", False) else "execution_failed"))
        engine.fail_run(package["run_id"], str(e), unknown=getattr(e, "unknown", False), usage=getattr(e, "usage", usage), failure=failure)
        if hasattr(executor, "failed"):
            executor.failed(e)
        if hasattr(executor, "feedback") and executor.feedback(package, e):
            return {"action": "correction", "run_id": package["run_id"], "reason": str(e), "failure": failure}
        return {"action": "blocked", "run_id": package["run_id"], "reason": str(e), "failure": failure}
    except BaseException as error:
        engine.fail_run(package["run_id"], "执行被中断；先核对结果", unknown=True, usage=getattr(error, "usage", usage))
        raise


def test_connection(engine, executor):
    """Caller holds the dispatch lock and authorizes one charged probe."""
    engine.recover()
    package = engine.begin_connection_test(executor.metadata)
    try:
        result, usage = executor.execute(package)
        engine.finish_connection_test(package["run_id"], result, usage)
        return {"action": "connection_test", "run_id": package["run_id"], "status": "succeeded", "usage": engine.usage()[-1]["usage"]}
    except (ExecutionFailure, Rejected, OSError, ValueError) as error:
        failure = public_failure(getattr(error, "failure", None)) or issue("execution_unknown" if getattr(error, "unknown", False) else "execution_failed")
        engine.fail_run(package["run_id"], str(error), unknown=getattr(error, "unknown", False), usage=getattr(error, "usage", {}), failure=failure)
        return {"action": "connection_test", "run_id": package["run_id"], "status": "unknown" if getattr(error, "unknown", False) else "failed", "message": failure["message"], "failure": failure}
    except BaseException:
        engine.fail_run(package["run_id"], "连接测试被中断；远程结果未知", unknown=True)
        raise


def run(engine, executor, max_steps):
    if type(max_steps) is not int or not 1 <= max_steps <= 10000:
        raise Rejected("必须提供有限正整数步数")
    actions = []
    with exclusive(engine), activity(engine):
        # A factory resolves mutable host settings only after the dispatch lock is held.
        executor = executor() if callable(executor) else executor
        engine.recover()
        initial_calls=reserved_calls(engine)
        for _ in range(max_steps):
            remaining=max_steps-(reserved_calls(engine)-initial_calls)
            if remaining<=0:break
            try:
                action = step(engine, executor, remaining)
            except Rejected as e:
                action = {"action": "blocked", "reason": str(e)}
            actions.append(action)
            if action["action"] in ("wait", "blocked", "paused"):
                break
        if actions and actions[-1]["action"] == "correction":
            actions[-1] = actions[-1] | {"action": "blocked", "reason": "本次调用步数已用完；组织提议尚待修正"}
    return actions


def watch(engine, executor, max_steps, max_seconds, poll_seconds=1):
    """Wait for external/due events without model calls. Lifetime is bounded between calls."""
    if type(max_steps) is not int or not 1 <= max_steps <= 10000 or type(max_seconds) is not int or not 1 <= max_seconds <= 86400:
        raise Rejected("watch 必须提供有限的调用步数和运行秒数")
    deadline = time.monotonic() + max_seconds
    actions = []
    calls = 0
    with exclusive(engine), activity(engine):
        executor = executor() if callable(executor) else executor
        engine.recover()
        initial_calls=reserved_calls(engine)
        while calls < max_steps and time.monotonic() < deadline:
            try:
                action = step(engine, executor, max_steps-calls)
            except Rejected as e:
                action = {"action": "blocked", "reason": str(e)}
            if action["action"] == "wait":
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    time.sleep(min(poll_seconds, remaining))
                continue
            actions.append(action)
            if action["action"] in ("blocked", "paused"):
                break
            calls=reserved_calls(engine)-initial_calls
    if actions and actions[-1]["action"] == "correction":
        actions[-1] = actions[-1] | {"action": "blocked", "reason": "本次运行额度或时间已用完；组织提议尚待修正"}
    return actions or [{"action": "wait", "reason": "等待期间没有新事件"}]
