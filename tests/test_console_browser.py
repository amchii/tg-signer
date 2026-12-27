"""可选浏览器测试，使用真实页面、FastAPI TestClient 和离线 Telegram 会话。"""

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from pyrogram import raw

from tests.test_api import AUTH, TOKEN
from tg_signer import core
from tg_signer.api import ApiSettings, create_app
from tg_signer.sign_record_store import SignRecordStore

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect


@pytest.fixture
def console(tmp_path, monkeypatch, telegram_server, request):
    monkeypatch.setattr(core, "_API_MIN_INTERVAL_SECONDS", 0)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = ApiSettings(
        workdir=tmp_path,
        session_dir=tmp_path / "sessions",
        api_token=TOKEN,
        account="alice",
        stop_timeout=0.5,
    )
    telegram_server.responses[raw.functions.messages.SendMessage] = lambda q: (
        telegram_server.updates(telegram_server.message(text=q.message))
    )
    with TestClient(create_app(settings)) as client:
        for account in getattr(request, "param", ("alice", "bob")):
            login = client.post(
                "/api/v1/accounts/login",
                headers=AUTH,
                json={
                    "account": account,
                    "session_string": telegram_server.session_string,
                },
            )
            assert login.status_code == 200
            client.post(
                "/api/v1/chats/refresh", headers=AUTH, json={"account": account}
            ).raise_for_status()

        def handle(route):
            req = route.request
            url = urlsplit(req.url)
            if url.hostname != "console.test":
                return route.abort()
            headers = {
                key: value
                for key, value in req.headers.items()
                if key in {"authorization", "content-type"}
            }
            response = client.request(
                req.method, req.url, headers=headers, content=req.post_data_buffer
            )
            route.fulfill(
                status=response.status_code,
                headers=dict(response.headers),
                body=response.content,
            )

        with playwright.sync_playwright() as driver:
            executable = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
            if not executable and not Path(driver.chromium.executable_path).is_file():
                pytest.skip("浏览器测试需要 Chromium")
            browser = driver.chromium.launch(executable_path=executable)
            try:
                page = browser.new_page(viewport={"width": 1360, "height": 900})
                page.set_default_timeout(6000)
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.route("**/*", handle)
                page.goto("http://console.test/console/")
                page.fill("#api-token", TOKEN)
                page.click("#auth-form button[type=submit]")
                expect(page.locator(".app-shell")).to_be_visible()
                yield page
                assert not errors
            finally:
                browser.close()


@pytest.mark.parametrize("console", [()], indirect=True)
def test_first_login_from_draft_and_chat_discovery(console, telegram_server):
    page = console
    expect(page.locator("#first-account")).to_be_visible()
    expect(page.locator("#quick-start")).to_be_hidden()
    page.click('.setup-options a[href="#/configs"]')
    page.fill("#config-name", "我的签到")
    page.click("#add-chat")
    page.click("#cancel-login")
    expect(page.locator("#config-name")).to_have_value("我的签到")
    page.click("#add-chat")
    page.select_option("#login-method", "session_string")
    page.fill("#login-value", telegram_server.session_string)
    page.click("#submit-login")
    page.select_option("#chat-list", index=0)
    page.select_option("#chat-topic", "7")
    page.click("#choose-chat")
    expect(page.locator("#config-name")).to_have_value("我的签到")
    expect(page.get_by_label("话题 ID", exact=True)).to_have_value("7")
    page.once("dialog", lambda d: d.accept())
    page.click('.nav-item[href="#/overview"]')
    expect(page.locator("#setup-title")).to_contain_text("你想让账户做什么")
    expect(page.locator("#first-account")).to_be_hidden()
    assert not any(
        isinstance(q, raw.functions.messages.SendMessage)
        for q in telegram_server.queries
    )


def test_create_check_in_and_read_logs(console, telegram_server):
    page = console
    page.click('.nav-item[href="#/configs"]')
    page.fill("#config-name", "daily")
    page.click("#add-chat")
    page.select_option("#chat-list", index=0)
    page.select_option("#chat-topic", "7")
    page.click("#choose-chat")
    page.get_by_label("发送内容", exact=True).fill("checkin")
    page.get_by_label("动作间隔（秒）", exact=True).fill("0")
    page.get_by_text("随机延迟与对话间隔", exact=True).click()
    page.get_by_label("对话间隔（秒）", exact=True).fill("0")
    page.click("#save-config")
    expect(page.locator("#config-status")).to_contain_text("已保存")
    page.click("#run-config")
    expect(page.locator("#task-review")).to_contain_text("话题 7")
    expect(page.locator("#task-review")).to_contain_text("checkin")
    expect(page.locator("#task-effect")).to_contain_text("实际发送")
    page.click("#submit-task")
    expect(page.locator("#config-status button")).to_contain_text("查看本次日志")
    page.click('.nav-item[href="#/tasks"]')
    expect(page.locator("#task-table-body")).to_contain_text("签到成功 1/1")
    page.click("#task-table-body .task-identity")
    expect(page.locator("#task-log-view")).to_contain_text("任务已完成")
    page.fill("#task-log-dialog input[type=search]", "任务已完成")
    expect(page.locator("#task-log-view")).not_to_contain_text("开始登录")
    page.click("#task-log-dialog .dialog-close")
    page.click('.nav-item[href="#/activity"]')
    expect(page.locator("#record-metrics")).to_contain_text("100.0%")
    sent = [
        q
        for q in telegram_server.queries
        if isinstance(q, raw.functions.messages.SendMessage)
    ]
    assert (
        len(sent) == 1
        and sent[0].message == "checkin"
        and sent[0].reply_to.reply_to_msg_id == 7
    )


@pytest.mark.parametrize("console", [()], indirect=True)
def test_start_dialog_guides_to_config_and_login(console, telegram_server):
    page = console
    page.click('.nav-item[href="#/tasks"]')
    page.click("#quick-start")
    expect(page.locator("#submit-task")).to_be_disabled()
    page.click("#task-name-help a")
    page.get_by_role("button", name="使用示例「每日签到」").click()
    page.locator(".chat-id").fill("@example")
    expect(page.locator("#run-config")).to_be_hidden()
    page.click("#save-config")
    page.click("#start-config")
    expect(page.locator("#submit-task")).to_be_disabled()
    page.click("#task-login")
    page.select_option("#login-method", "session_string")
    page.fill("#login-value", telegram_server.session_string)
    page.click("#submit-login")
    expect(page.locator("#submit-task")).to_be_enabled()
    expect(page.locator("#task-account")).to_have_value("alice")
    expect(page.locator("#task-name")).to_have_value("每日签到")
    expect(page.locator("#task-effect")).to_contain_text("没有成功记录")
    expect(page.locator("#task-dialog-count")).to_be_hidden()
    page.select_option("#task-mode", "one_shot")
    expect(page.locator("#task-effect")).to_contain_text("立即执行")
    expect(page.locator("#task-review")).not_to_contain_text("06:00")
    page.click("#cancel-task-dialog")
    page.click("#new-config")
    page.get_by_role("button", name="使用示例「每日签到」").click()
    expect(page.locator("#config-name")).to_have_value("每日签到 2")
    page.locator(".chat-id").fill("@second")
    page.click("#save-config")
    expect(page.locator("#config-status")).to_contain_text("已保存")
    page.click('.nav-item[href="#/overview"]')
    page.click("#quick-start")
    expect(page.locator("#task-name")).to_have_value("")
    expect(page.locator("#submit-task")).to_be_disabled()
    page.select_option("#task-name", "每日签到 2")
    expect(page.locator("#task-review")).to_contain_text("@second")
    page.select_option("#task-name", "每日签到")
    expect(page.locator("#task-review")).to_contain_text("@example")
    page.select_option("#task-kind", "monitor")
    expect(page.locator("#task-review")).to_be_hidden()
    expect(page.locator("#submit-task")).to_be_disabled()
    assert not any(
        isinstance(q, raw.functions.messages.SendMessage)
        for q in telegram_server.queries
    )


def test_check_in_example_schedule_and_inline_errors(console, telegram_server):
    page = console
    page.set_viewport_size({"width": 375, "height": 812})
    page.click('.nav-item[href="#/configs"]')
    page.click("#save-config")
    expect(page.locator("#config-name")).to_be_focused()
    page.fill("#config-name", "早安")
    page.get_by_role("button", name="按钮签到").click()
    expect(page.locator(".signer-chat .inline-field button")).to_be_focused()
    expect(page.get_by_label("按钮文字", exact=True)).to_be_in_viewport()
    expect(page.locator("#config-name")).to_have_value("早安")
    expect(page.get_by_label("发送内容", exact=True)).to_have_value("/start")
    expect(page.get_by_label("按钮文字", exact=True)).to_have_value("签到")
    page.click("#validate-config")
    expect(page.locator(".chat-id")).to_be_focused()
    expect(page.locator("#config-error")).to_contain_text("@用户名")
    page.locator(".chat-id").fill("@example_bot")
    expect(page.locator("#config-error")).to_have_count(0)

    period = page.get_by_label("执行周期", exact=True)
    period.select_option("1-5")
    page.locator(".schedule-editor input").fill("08:25")
    page.get_by_text("预览未来 5 次签到时间").click()
    expect(page.locator("dialog[open] .result-row")).to_have_count(5)
    page.click("dialog[open] .dialog-close")
    page.click("#json-mode")
    data = json.loads(page.locator("#config-editor").input_value())
    assert data["sign_at"] == "25 8 * * 1-5"
    page.click("#form-mode")
    expect(period).to_have_value("1-5")
    period.select_option("cron")
    cron = page.get_by_label("Cron 表达式", exact=True).first
    expect(cron).to_have_value("25 8 * * 1-5")
    cron.fill("abc")
    page.click("#validate-config")
    expect(page.locator("#config-error")).to_contain_text("Cron")
    cron.fill("0 8,16 * * *")
    page.get_by_text("随机延迟与对话间隔", exact=True).click()
    delay = page.get_by_label("随机延迟（秒）", exact=True).first
    delay.fill("-1")
    page.get_by_text("随机延迟与对话间隔", exact=True).click()
    page.click("#save-config")
    expect(delay).to_be_focused()
    delay.fill("120")
    page.click("#save-config")
    expect(page.locator("#config-status")).to_contain_text("已保存")
    expect(cron).to_have_value("0 8,16 * * *")
    expect(delay).to_be_visible()
    expect(delay).to_have_value("120")
    expect(page.locator("#config-review")).to_contain_text("随机延迟 0–120 秒")
    expect(page.locator("#start-config")).to_have_class("button button-primary")
    assert not any(
        isinstance(q, raw.functions.messages.SendMessage)
        for q in telegram_server.queries
    )


def test_monitor_automation_and_multiple_accounts(console, telegram_server):
    page = console
    page.click('.nav-item[href="#/configs"]')
    page.click('#config-kind a[href="#/configs/monitor"]')
    page.get_by_text("＋ 添加监控项", exact=True).click()
    page.fill("#config-name", "watch")
    page.get_by_label("监听对话", exact=True).fill("-1000000000005")
    page.get_by_label("匹配内容", exact=True).fill("hello")
    page.get_by_label("默认回复（留空不发）", exact=True).fill("world")
    page.click("#preview-config")
    view = page.get_by_role("dialog")
    view.get_by_label("消息文本").fill("HELLO")
    view.get_by_text("测试匹配").click()
    expect(view.locator(".result-list")).to_contain_text("world")
    view.locator(".dialog-close").click()
    page.click("#save-config")
    expect(page.locator("#config-status")).to_contain_text("已保存")
    page.click("#start-config")
    expect(page.locator("#task-kind")).to_have_value("monitor")
    page.check("#task-multi")
    page.click("#task-all-accounts")
    page.on("dialog", lambda d: d.accept())
    page.click("#submit-task")
    page.click('.nav-item[href="#/tasks"]')
    expect(page.locator("#task-table-body .status-running")).to_have_count(2)
    page.check("#task-select-all")
    page.click("[data-control=pause]")
    expect(page.locator("#task-table-body .status-paused")).to_have_count(2)
    page.click('.nav-item[href="#/configs"]')
    page.click('#config-kind a[href="#/configs/automation"]')
    page.set_viewport_size({"width": 375, "height": 812})
    page.get_by_text("＋ 添加规则", exact=True).click()
    page.fill("#config-name", "auto")
    page.get_by_label("匹配内容", exact=True).fill("hello")
    page.get_by_label("文本或模板", exact=True).fill("reply")
    page.click("#json-mode")
    data = json.loads(page.locator("#config-editor").input_value())
    assert data["rules"][0]["handlers"][0]["handler"] == "send_text"
    page.click("#form-mode")
    page.click("#save-config")
    expect(page.locator("#config-status")).to_contain_text("已保存")
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    assert not any(
        isinstance(q, raw.functions.messages.SendMessage)
        for q in telegram_server.queries
    )


def test_rule_examples_preview_and_scope(console, telegram_server):
    page = console
    page.click('.setup-options a[href="#/configs/monitor"]')
    page.get_by_role("button", name="关键词回复").click()
    page.get_by_label("监听对话", exact=True).fill("@example")
    review = page.locator("#config-review")
    expect(review).to_contain_text("营业时间")
    page.click("#preview-config")
    view = page.get_by_role("dialog")
    expect(view.get_by_label("消息文本")).to_have_value("营业时间")
    view.get_by_text("测试匹配").click()
    expect(view.locator(".result-list")).to_contain_text("每天 9:00 到 18:00")
    view.get_by_label("消息文本").fill("你好")
    view.get_by_text("测试匹配").click()
    expect(view.locator(".result-list")).to_contain_text("没有命中")
    view.locator(".dialog-close").click()
    page.once("dialog", lambda d: d.accept())
    page.click("#new-config")
    page.get_by_role("button", name="AI 答疑").click()
    expect(review).to_contain_text("AI 密钥")
    page.once("dialog", lambda d: d.accept())
    page.click('#config-kind a[href="#/configs/automation"]')
    page.get_by_role("button", name="关键词转发").click()
    source = page.get_by_label("监听对话", exact=True)
    page.get_by_label("转发目标", exact=True).fill("@destination")
    page.click("#save-config")
    expect(source).to_be_focused()
    page.get_by_text("不限来源对话", exact=True).click()
    expect(review).to_contain_text("所有对话")
    source.fill("@source")
    expect(review).to_contain_text("@source")
    expect(review).not_to_contain_text("所有对话")
    page.click("#preview-config")
    expect(view.get_by_label("来源对话")).to_have_value("@source")
    expect(view.get_by_label("消息文本")).to_have_value("通知")
    view.get_by_text("测试匹配").click()
    expect(view.locator(".result-list")).to_contain_text("转发原消息")
    view.locator(".dialog-close").click()
    assert not any(
        isinstance(
            q,
            (
                raw.functions.messages.SendMessage,
                raw.functions.messages.ForwardMessages,
            ),
        )
        for q in telegram_server.queries
    )


def test_timer_example_and_custom_interval(console):
    page = console
    page.click('.setup-options a[href="#/configs/automation"]')
    page.get_by_role("button", name="工作日提醒").click()
    expect(page.locator("#preview-config")).to_be_hidden()
    expect(page.locator("#config-review")).to_contain_text("周一至周五 09:00")
    page.click("#validate-config")
    destination = page.get_by_label("目标对话", exact=True)
    expect(destination).to_be_focused()
    destination.fill("-1000000000005")
    page.get_by_label("执行周期", exact=True).select_option("interval")
    page.get_by_label("固定间隔（秒）", exact=True).fill("300")
    page.click("#save-config")
    expect(page.locator("#config-status")).to_contain_text("已保存")
    expect(page.locator("#config-review")).to_contain_text("每 300 秒")
    page.click("#json-mode")
    data = json.loads(page.locator("#config-editor").input_value())["rules"][0]
    params = data["triggers"][0]["params"]
    assert params.get("cron") is None and params["interval_seconds"] == 300
    assert data["handlers"][0]["params"]["chat_id"] == -1000000000005


def test_message_tools_and_settings(console, telegram_server):
    page = console
    page.click('.nav-item[href="#/tools"]')
    page.click('a[href="#/tools/topics"]')
    page.fill("#tool-chat", "-1000000000005")
    page.click("#tool-submit")
    page.click("#tool-result button")
    expect(page.locator("#tool-topic")).to_have_value("7")
    page.fill("#tool-text", "hello")
    page.once("dialog", lambda d: d.dismiss())
    page.click("#tool-submit")
    assert not any(
        isinstance(q, raw.functions.messages.SendMessage)
        for q in telegram_server.queries
    )
    page.once("dialog", lambda d: d.accept())
    page.click("#tool-submit")
    expect(page.locator("#tool-result")).to_contain_text("消息已发送")
    page.click('.nav-item[href="#/settings"]')
    page.fill("#ai-key", "dummy-for-offline-test")
    page.fill("#ai-model", "offline-model")
    page.get_by_text("保存 AI 设置", exact=True).click()
    expect(page.locator("#ai-key")).to_have_value("")
    page.select_option("#settings-account", "bob")
    page.get_by_text("保存服务设置", exact=True).click()
    expect(page.locator("#settings-grid")).to_contain_text("服务设置已保存")
    page.reload()
    expect(page.locator("#ai-model")).to_have_value("offline-model")
    expect(page.locator("#ai-key")).to_have_value("")
    page.click("#quick-start")
    expect(page.locator("#task-account")).to_have_value("bob")


def test_yaml_draft_and_backup(console, tmp_path):
    pytest.importorskip("yaml")
    page = console
    page.click('.nav-item[href="#/configs"]')
    page.click('#config-kind a[href="#/configs/automation"]')
    expect(page.locator("#yaml-mode")).to_be_visible()
    page.fill("#config-name", "sample")
    page.click("#yaml-mode")
    text = "# 保留注释\nrules: []\n"
    page.get_by_label("YAML 配置内容").fill(text)
    page.click("#save-config")
    expect(page.locator("#config-status")).to_contain_text("已保存")
    text = "# 新的注释\nrules: []\n"
    page.get_by_label("YAML 配置内容").fill(text)
    page.click("#form-mode")
    expect(page.locator("#dirty-indicator")).to_be_visible()
    page.click("#save-config")
    expect(page.locator("#config-status")).to_contain_text("已保存")
    expect(page.locator("#config-editor")).to_have_value(text)
    page.on("dialog", lambda d: d.accept())
    with page.expect_download() as info:
        page.click("#backup-configs")
    path = tmp_path / "backup.json"
    info.value.save_as(path)
    assert json.loads(path.read_text(encoding="utf-8"))["configs"] == [
        {"kind": "automation", "name": "sample", "content": text}
    ]
    page.click("#delete-config")
    expect(page.locator("#config-list")).to_contain_text("暂无配置")
    with page.expect_file_chooser() as chooser:
        page.click("#restore-configs")
    chooser.value.set_files(path)
    expect(page.locator("#config-editor")).to_have_value(text)


def test_calendar_navigation_and_filtered_csv(console, tmp_path):
    page = console
    store = SignRecordStore(tmp_path)
    for n in range(1, 25):
        day = f"2026-01-{n:02d}"
        store.upsert_record("daily", "1", day, day + "T08:00:00+08:00")
    store.record_stats("daily", "1", "2026-01-01", 2, 1)
    page.click('.nav-item[href="#/activity"]')
    expect(page.locator(".record-row")).to_have_count(20)
    page.fill("#record-from", "2026-01-01")
    page.locator(".calendar-grid button.has-failure").click()
    expect(page.locator("#record-metrics")).to_contain_text("50.0%")
    expect(page.locator(".record-row")).to_have_count(1)
    page.locator('.calendar-grid button[aria-label^="2026-01-02"]').click()
    expect(page.locator("#record-list")).to_contain_text("2026-01-02")
    page.locator('.calendar-grid button[aria-pressed="true"]').click()
    expect(page.locator(".record-row")).to_have_count(20)
    page.click("#record-next")
    expect(page.locator(".record-row")).to_have_count(4)
    with page.expect_download() as info:
        page.click("#record-export")
    path = tmp_path / "records.csv"
    info.value.save_as(path)
    assert len(path.read_text(encoding="utf-8").splitlines()) == 25
    page.click(".nav-item[href='#/configs']")
    expect(page.locator("#config-name")).to_be_visible()
    assert page.evaluate("window.scrollY") == 0
