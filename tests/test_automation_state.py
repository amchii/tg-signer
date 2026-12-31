import json
import logging
from datetime import datetime, timezone

import pytest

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


@pytest.mark.parametrize("new_chat", [-1002, "@other", None])
def test_changing_timer_chat_discards_pending_run(tmp_path, new_chat):
    path = tmp_path / "state.json"
    log = logging.getLogger("test")
    store = RuleStateStore(path, log)
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.sync_schedule("r", "t", TimerTriggerParams(chat_id=-1001))
    store.set_trigger_next_run("r", "t", now)
    store.record_run("r", "t", now, "completed")
    store.save()

    reopened = RuleStateStore(path, log)
    reopened.sync_schedule("r", "t", TimerTriggerParams(chat_id=-1001))
    assert reopened.get_trigger_next_run("r", "t") == now
    reopened.sync_schedule("r", "t", TimerTriggerParams(chat_id=new_chat))
    reopened.save()
    saved = RuleStateStore(path, log)
    assert saved.get_trigger_next_run("r", "t") is None
    assert saved.get_trigger_state("r", "t")["count"] == 1


def test_legacy_schedule_retains_pending_run_until_chat_changes(tmp_path):
    path = tmp_path / "state.json"
    log = logging.getLogger("test")
    store = RuleStateStore(path, log)
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.get_trigger_state("r", "t")["schedule"] = [None, None, 0]
    store.set_trigger_next_run("r", "t", now)
    store.sync_schedule("r", "t", TimerTriggerParams(chat_id="@first"))
    store.save()

    reopened = RuleStateStore(path, log)
    assert reopened.get_trigger_next_run("r", "t") == now
    reopened.sync_schedule("r", "t", TimerTriggerParams(chat_id="@second"))
    assert reopened.get_trigger_next_run("r", "t") is None


def test_timer_username_case_preserves_pending_run(tmp_path):
    store = RuleStateStore(tmp_path / "state.json", logging.getLogger("test"))
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.sync_schedule("r", "t", TimerTriggerParams(chat_id="@MyGroup"))
    store.set_trigger_next_run("r", "t", now)
    store.sync_schedule("r", "t", TimerTriggerParams(chat_id="@mygroup"))
    assert store.get_trigger_next_run("r", "t") == now


def test_timer_compares_effective_targets_across_restarts(tmp_path):
    path = tmp_path / "state.json"
    log = logging.getLogger("test")
    store = RuleStateStore(path, log)
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store.sync_schedule("r", "t", TimerTriggerParams(chat_id=1), [10, "@Group"])
    store.set_trigger_next_run("r", "t", now)
    store.save()

    reopened = RuleStateStore(path, log)
    params = TimerTriggerParams(chat_id=2)
    reopened.sync_schedule("r", "t", params, ["@group", 10])
    assert reopened.get_trigger_next_run("r", "t") == now
    reopened.sync_schedule("r", "t", params, ["@group", 20])
    assert reopened.get_trigger_next_run("r", "t") is None
