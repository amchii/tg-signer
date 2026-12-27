import json
import logging
from datetime import datetime, timezone

from tg_signer.automation.models import RuleStateStore
from tg_signer.config import TimerTriggerParams


def test_rule_state_store_roundtrip(tmp_path):
    """状态文件写入后应能按 rule/trigger 维度完整回读。"""
    path = tmp_path / "state.json"
    store = RuleStateStore(path, logging.getLogger("test"))
    dt = datetime(2024, 1, 1, 12, 0, tzinfo=timezone.utc)

    store.set_rule_vars("r1", {"a": 1})
    store.set_trigger_next_run("r1", "t1", dt)
    store.save(force=True)

    store2 = RuleStateStore(path, logging.getLogger("test"))
    assert store2.get_rule_vars("r1")["a"] == 1
    assert store2.get_trigger_next_run("r1", "t1") == dt


def test_multi_account_state_keeps_legacy_owner_and_independent_timers(tmp_path):
    log = logging.getLogger("test")
    path = tmp_path / "state.json"
    path.write_text(
        json.dumps({"rules": {"r": {"vars": {"balance": 5}, "triggers": {}}}})
    )
    first = RuleStateStore.for_user(tmp_path, 101, log)
    second = RuleStateStore.for_user(tmp_path, 202, log)
    assert first.path == path and second.path != path
    assert first.get_rule_vars("r") == {"balance": 5}
    assert second.get_rule_vars("r") == {}
    second.set_rule_vars("r", {"balance": 9})
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    second.set_trigger_next_run("r", "timer", now)
    second.sync_schedule("r", "timer", TimerTriggerParams(interval_seconds=30))
    second.save()

    reopened = RuleStateStore.for_user(tmp_path, 202, log)
    assert reopened.get_rule_vars("r") == {"balance": 9}
    reopened.sync_schedule("r", "timer", TimerTriggerParams(interval_seconds=30))
    assert reopened.get_trigger_next_run("r", "timer") == now
    reopened.sync_schedule("r", "timer", TimerTriggerParams(cron="0 9 * * *"))
    assert reopened.get_trigger_next_run("r", "timer") is None
    assert RuleStateStore.for_user(tmp_path, 101, log).get_rule_vars("r") == {
        "balance": 5
    }
