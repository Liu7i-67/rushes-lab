"""订阅上传提醒 — 去重/扇出/权限复核/企微推送测试(§8 后端 7-9)。

需求依据:`docs/qdev/2026-12-03-project-subscription-notify.md`(F8-F12 / D7 /
D9 / D14;§8 测试功能点后端 7「去重」、8「扇出」、9「wecom_webhook 服务」)。

分层:
- DB 直造 project/folder/asset/user/subscription(get_sessionmaker,容器内跑;
  不走 API/FGA 慢路径);
- Redis 用 tests/helpers/fake_redis.FakeRedis(可手拨时钟驱动 60s 窗口);
- FGA 检查 monkeypatch ``subscription_notify._get_permissions`` 注入 stub
  (不真连 OpenFGA;can_view / 系统 admin 由用例控制);
- 企微 ``httpx.AsyncClient`` monkeypatch(断言 URL + payload + 首行文案 + 重试调用次数,不真发);
- SMTP ``notifications._maybe_send_email`` monkeypatch 记录调用
  (断言 upload_alert 不带邮件,D7)。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from app.db.session import get_sessionmaker
from app.db.tables import (
    Asset,
    AuditEvent,
    Folder,
    Notification,
    Organization,
    Project,
    ProjectSubscription,
    User,
)
from app.services.notifications import KIND_UPLOAD_ALERT, _web_url
from app.services.subscription_notify import DEDUP_WINDOW_SECONDS, run_upload_alert_bg
from app.services.wecom_webhook import send_wecom_text
from app.settings import get_settings
from tests.helpers.fake_redis import FakeClock, FakeRedis

# 用户提供的企微测试 webhook(文档 §10;正则合法,测试内绝不真发)
GOOD_WEBHOOK = (
    "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
    "?key=a72450dd-0be0-4fe5-848c-052cdf1b4d28"
)


def _uniq(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


# ─── 测试替身 ─────────────────────────────────────────────────────────────────
class _PermsStub:
    """PermissionsService 形状的替身(can_view / 系统 admin 由用例配置)。"""

    def __init__(self, *, can_view: bool = True, is_admin: bool = False):
        self.can_view = can_view
        self.is_admin = is_admin
        self.check_calls: list[tuple[str, str, str]] = []

    async def check(
        self, *, user_subject: str, relation: str, object_type: str,
        object_id: str, current_time=None,
    ) -> bool:
        self.check_calls.append((user_subject, relation, object_id))
        assert relation == "can_view" and object_type == "project"
        return self.can_view

    async def is_org_admin(self, *, user_id: str, organization_tenant_key: str) -> bool:
        return self.is_admin


def _install_perms(monkeypatch, *, can_view: bool = True, is_admin: bool = False) -> _PermsStub:
    import app.services.subscription_notify as sn

    stub = _PermsStub(can_view=can_view, is_admin=is_admin)
    monkeypatch.setattr(sn, "_get_permissions", lambda: stub)
    return stub


class _FakeResp:
    def __init__(self, status_code: int = 200, payload: dict | None = None, text: str = ""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {"errcode": 0, "errmsg": "ok"}
        self.text = text or str(self._payload)

    def json(self) -> dict:
        return self._payload


def _install_fake_httpx(
    monkeypatch, *, resp: _FakeResp | Any = None, exc: Exception | None = None,
    results: list[Any] | None = None,
):
    """monkeypatch httpx.AsyncClient → 记录每次 post 尝试(含抛异常的)。

    三选一:resp 每次返回该响应 / exc 每次抛该异常 / results 按调用次序给
    响应或异常实例(超出后重复末项);每次尝试都记入 calls 以断言重试次数。
    """
    import app.services.wecom_webhook as ww

    calls: list[dict] = []
    inits: list[dict] = []

    class _Client:
        def __init__(self, **kwargs):
            inits.append(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            return False

        async def post(self, url, json=None):
            calls.append({"url": url, "json": json})
            if results is not None:
                outcome: Any = results[min(len(calls) - 1, len(results) - 1)]
            elif exc is not None:
                outcome = exc
            else:
                outcome = resp or _FakeResp()
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    monkeypatch.setattr(ww.httpx, "AsyncClient", _Client)
    return calls, inits


def _install_email_recorder(monkeypatch) -> list[dict]:
    import app.services.notifications as notif_mod

    sent: list[dict] = []

    async def _recorder(settings, **kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(notif_mod, "_maybe_send_email", _recorder)
    return sent


# ─── DB 造数 / 清理 ───────────────────────────────────────────────────────────
async def _make_fixture(
    *,
    channels: list[str],
    webhook: str | None = None,
    visibility: str = "private",
    project_name: str | None = None,
) -> dict:
    """直造 subscriber user + project + folder + asset + subscription → 行字典。"""
    async with get_sessionmaker()() as db:
        org = (await db.execute(select(Organization).limit(1))).scalars().first()
        assert org is not None, "需要 default organization(seed 后必有)"
        user = User(name=_uniq("订阅者"))
        db.add(user)
        await db.flush()
        project = Project(
            code=f"ntf-{uuid.uuid4().hex[:12]}",
            name=project_name or _uniq("提醒项目"),
            minio_bucket="ms-dev", organization_id=org.id, visibility=visibility,
        )
        db.add(project)
        await db.flush()
        folder = Folder(
            project_id=project.id, name=_uniq("提醒文件夹"),
            minio_prefix=f"{project.code}/{uuid.uuid4().hex[:8]}",
        )
        db.add(folder)
        await db.flush()
        asset = Asset(
            folder_id=folder.id, filename="demo.mp4",
            minio_bucket="ms-dev", minio_key=f"{folder.minio_prefix}/demo.mp4",
            size_bytes=123, uploader_id=user.id,
        )
        db.add(asset)
        await db.flush()
        sub = ProjectSubscription(
            user_id=user.id, project_id=project.id, channels=channels, wecom_webhook=webhook,
        )
        db.add(sub)
        await db.commit()
        return {
            "user_id": user.id, "project": project, "folder": folder,
            "asset": asset, "sub_id": sub.id,
        }


async def _cleanup_fixture(fx: dict) -> None:
    """按 FK 反序直删(通知 → 订阅 → asset → folder → project → user)。"""
    async with get_sessionmaker()() as db:
        for n in (await db.execute(
            select(Notification).where(Notification.user_id == fx["user_id"]),
        )).scalars().all():
            await db.delete(n)
        for cls, oid in (
            (ProjectSubscription, fx["sub_id"]),
            (Asset, fx["asset"].id),
            (Folder, fx["folder"].id),
            (Project, fx["project"].id),
            (User, fx["user_id"]),
        ):
            obj = await db.get(cls, oid)
            if obj is not None:
                await db.delete(obj)
        await db.commit()


async def _notification_count(user_id) -> int:
    async with get_sessionmaker()() as db:
        return (await db.execute(
            select(func.count()).select_from(Notification).where(
                Notification.user_id == user_id, Notification.kind == KIND_UPLOAD_ALERT,
            ),
        )).scalar_one()


# ─── §8 测试 8:扇出(app 渠道 / wecom 渠道 / 双渠道 / 无权跳过 / 项目已删)────
async def test_app_channel_fanout_no_email(monkeypatch):
    fx = await _make_fixture(channels=["app"])
    fake = FakeRedis()
    emails = _install_email_recorder(monkeypatch)
    _install_perms(monkeypatch, can_view=True)
    try:
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=fake)
        assert await _notification_count(fx["user_id"]) == 1
        async with get_sessionmaker()() as db:
            row = (await db.execute(
                select(Notification).where(
                    Notification.user_id == fx["user_id"], Notification.kind == KIND_UPLOAD_ALERT,
                ),
            )).scalars().one()
            expected_link = _web_url(
                get_settings(), "projects", str(fx["project"].id), "folders", str(fx["folder"].id),
            )
            assert row.title == f"你关注的「{fx['project'].name}」有新素材上传"
            assert row.body == f"{fx['asset'].filename} 已上传至「{fx['folder'].name}」"
            assert row.link == expected_link
            assert row.read_at is None
            # 一条 notification_sent 审计(details 记 kind/收件人数)
            audit = (await db.execute(
                select(AuditEvent).where(
                    AuditEvent.event_type == "notification_sent",
                    AuditEvent.target_project_id == fx["project"].id,
                    AuditEvent.details["kind"].astext == KIND_UPLOAD_ALERT,
                ),
            )).scalars().all()
            assert len(audit) == 1
            assert audit[0].details["recipient_count"] == 1
            assert audit[0].details["app_recipient_count"] == 1
            assert audit[0].details["wecom_total"] == 0
        # D7:upload_alert 不带邮件
        assert emails == []
        # 去重键已置
        assert await fake.get(f"sub:alert:{fx['project'].id}") == "1"
    finally:
        await _cleanup_fixture(fx)


async def test_wecom_channel_url_payload_first_line(monkeypatch):
    fx = await _make_fixture(channels=["wecom"], webhook=GOOD_WEBHOOK)
    fake = FakeRedis()
    calls, inits = _install_fake_httpx(monkeypatch)
    _install_perms(monkeypatch, can_view=True)
    try:
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=fake)
        assert await _notification_count(fx["user_id"]) == 0  # app 渠道未订阅 → 无站内
        assert len(calls) == 1
        assert calls[0]["url"] == GOOD_WEBHOOK
        first_line = f"你关注的「{fx['project'].name}」有新素材上传"
        assert calls[0]["json"] == {
            "msgtype": "text",
            "text": {"content": f"{first_line}\n{fx['asset'].filename} · {fx['folder'].name}"},
        }
        assert inits[0].get("timeout") == 5  # F11:5s 超时
    finally:
        await _cleanup_fixture(fx)


async def test_dual_channels_and_wecom_fail_isolated(monkeypatch):
    fx = await _make_fixture(channels=["app", "wecom"], webhook=GOOD_WEBHOOK)
    fake = FakeRedis()
    # 企微 errcode≠0 → False(F11:失败不影响其他渠道/订阅者)
    calls, _ = _install_fake_httpx(monkeypatch, resp=_FakeResp(payload={"errcode": 93000, "errmsg": "invalid webhook"}))
    _install_perms(monkeypatch, can_view=True)
    try:
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=fake)
        assert await _notification_count(fx["user_id"]) == 1  # app 渠道照常落库
        assert len(calls) == 1
        async with get_sessionmaker()() as db:
            audit = (await db.execute(
                select(AuditEvent).where(
                    AuditEvent.event_type == "notification_sent",
                    AuditEvent.target_project_id == fx["project"].id,
                ),
            )).scalars().one()
            assert audit.details["wecom_ok_count"] == 0
            assert audit.details["wecom_total"] == 1
    finally:
        await _cleanup_fixture(fx)


async def test_subscriber_without_can_view_skipped(monkeypatch):
    fx = await _make_fixture(channels=["app", "wecom"], webhook=GOOD_WEBHOOK)
    fake = FakeRedis()
    calls, _ = _install_fake_httpx(monkeypatch)
    stub = _install_perms(monkeypatch, can_view=False)
    try:
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=fake)
        # F12/D6:无权订阅者被跳过(fail-closed),双渠道都不发
        assert await _notification_count(fx["user_id"]) == 0
        assert calls == []
        assert stub.check_calls != []  # 确实做了一次 can_view 复核
        assert await fake.get(f"sub:alert:{fx['project'].id}") == "1"  # 窗口仍被首个事件消耗
    finally:
        await _cleanup_fixture(fx)


async def test_system_admin_subscriber_recheck_passes(monkeypatch):
    fx = await _make_fixture(channels=["app"])
    fake = FakeRedis()
    _install_email_recorder(monkeypatch)
    _install_perms(monkeypatch, can_view=False, is_admin=True)  # admin 直通
    try:
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=fake)
        assert await _notification_count(fx["user_id"]) == 1
    finally:
        await _cleanup_fixture(fx)


async def test_public_project_subscriber_no_fga_check(monkeypatch):
    fx = await _make_fixture(channels=["app"], visibility="public")
    fake = FakeRedis()
    stub = _install_perms(monkeypatch, can_view=False)
    try:
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=fake)
        # public 项目跳过 FGA(与 projects 详情端点同口径),照常发
        assert await _notification_count(fx["user_id"]) == 1
        assert stub.check_calls == []
    finally:
        await _cleanup_fixture(fx)


async def test_project_deleted_silent(monkeypatch):
    fx = await _make_fixture(channels=["app"])
    fake = FakeRedis()
    _install_perms(monkeypatch, can_view=True)
    try:
        async with get_sessionmaker()() as db:
            project = await db.get(Project, fx["project"].id)
            project.deleted_at = datetime.now(UTC)
            await db.commit()
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=fake)
        assert await _notification_count(fx["user_id"]) == 0
        assert await fake.get(f"sub:alert:{fx['project'].id}") is None  # 未消耗窗口
    finally:
        await _cleanup_fixture(fx)


async def test_missing_asset_silent(monkeypatch):
    fake = FakeRedis()
    _install_perms(monkeypatch, can_view=True)
    # 不存在的 asset id:静默返回不抛、不写任何东西
    await run_upload_alert_bg(str(uuid.uuid4()), redis_client=fake)
    assert fake._store == {}


# ─── §8 测试 7:去重(60s 窗口 / 跨项目互不影响 / Redis 降级放行)───────────────
async def test_dedup_60s_window(monkeypatch):
    fx = await _make_fixture(channels=["app"])
    clock = FakeClock()
    fake = FakeRedis(clock=clock)
    _install_perms(monkeypatch, can_view=True)
    try:
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=fake)
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=fake)
        assert await _notification_count(fx["user_id"]) == 1  # 窗口内第二次被吞
        clock.advance(DEDUP_WINDOW_SECONDS + 1)
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=fake)
        assert await _notification_count(fx["user_id"]) == 2  # 窗口过期后再次提醒
    finally:
        await _cleanup_fixture(fx)


async def test_dedup_independent_across_projects(monkeypatch):
    fx1 = await _make_fixture(channels=["app"])
    fx2 = await _make_fixture(channels=["app"])
    fake = FakeRedis()
    _install_perms(monkeypatch, can_view=True)
    try:
        await run_upload_alert_bg(str(fx1["asset"].id), redis_client=fake)
        await run_upload_alert_bg(str(fx2["asset"].id), redis_client=fake)
        assert await _notification_count(fx1["user_id"]) == 1
        assert await _notification_count(fx2["user_id"]) == 1
    finally:
        await _cleanup_fixture(fx1)
        await _cleanup_fixture(fx2)


async def test_redis_down_degrades_to_send(monkeypatch):
    fx = await _make_fixture(channels=["app"])
    _install_perms(monkeypatch, can_view=True)

    class _BrokenRedis:
        async def set(self, *args, **kwargs):
            raise ConnectionError("redis down")

    try:
        # F9:Redis 异常 → 降级放行(照发),且自身不抛
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=_BrokenRedis())
        assert await _notification_count(fx["user_id"]) == 1
    finally:
        await _cleanup_fixture(fx)


# ─── D14:项目名截断 ──────────────────────────────────────────────────────────
async def test_long_project_name_truncated(monkeypatch):
    long_name = "长" * 120
    fx = await _make_fixture(channels=["app"], project_name=long_name)
    fake = FakeRedis()
    _install_perms(monkeypatch, can_view=True)
    try:
        await run_upload_alert_bg(str(fx["asset"].id), redis_client=fake)
        async with get_sessionmaker()() as db:
            row = (await db.execute(
                select(Notification).where(
                    Notification.user_id == fx["user_id"], Notification.kind == KIND_UPLOAD_ALERT,
                ),
            )).scalars().one()
            assert row.title == f"你关注的「{'长' * 100}」有新素材上传"  # D14:截 100 字符
    finally:
        await _cleanup_fixture(fx)


# ─── §8 测试 9:wecom_webhook 服务单元(errcode / 异常 / 瞬时网络异常重试)───────
async def test_send_wecom_text_errcode_zero(monkeypatch):
    calls, _ = _install_fake_httpx(monkeypatch)
    assert await send_wecom_text(GOOD_WEBHOOK, "hello") is True
    assert len(calls) == 1  # 成功不重试
    assert calls[0]["json"] == {"msgtype": "text", "text": {"content": "hello"}}


async def test_send_wecom_text_errcode_nonzero_no_retry(monkeypatch):
    """①errcode≠0 属业务性失败,不重试:重发无意义,mock 只被调 1 次。"""
    calls, _ = _install_fake_httpx(monkeypatch, resp=_FakeResp(payload={"errcode": 93000}))
    assert await send_wecom_text(GOOD_WEBHOOK, "hello") is False
    assert len(calls) == 1


async def test_send_wecom_text_business_fail_no_retry(monkeypatch):
    """HTTP 非 200 / 非 JSON 响应均属业务性失败:不重试,各仅 1 次调用。"""

    class _BadResp:
        status_code = 200
        text = "<html>gateway</html>"

        def json(self):
            raise ValueError("not json")

    for fake_resp in (_FakeResp(status_code=500, payload={}), _BadResp()):
        calls, _ = _install_fake_httpx(monkeypatch, resp=fake_resp)
        assert await send_wecom_text(GOOD_WEBHOOK, "hello") is False
        assert len(calls) == 1


async def test_send_wecom_text_transient_retry_then_success(monkeypatch):
    """②瞬时网络异常重试一次:第一次 ConnectTimeout、第二次成功 → True,共调 2 次。"""
    calls, _ = _install_fake_httpx(
        monkeypatch, results=[httpx.ConnectTimeout("transient"), _FakeResp()],
    )
    assert await send_wecom_text(GOOD_WEBHOOK, "hello") is True
    assert len(calls) == 2


async def test_send_wecom_text_transient_twice_fail(monkeypatch):
    """③两次瞬时网络异常 → False 且共调用 2 次;绝不 raise(F11)。"""
    calls, _ = _install_fake_httpx(
        monkeypatch, results=[httpx.ReadTimeout("t1"), httpx.ConnectError("t2")],
    )
    assert await send_wecom_text(GOOD_WEBHOOK, "hello") is False
    assert len(calls) == 2


async def test_send_wecom_text_non_transient_exception_no_retry(monkeypatch):
    """重试白名单外异常(裸 TimeoutError 等)→ False,仅 1 次调用,不抛。"""
    calls, _ = _install_fake_httpx(monkeypatch, exc=TimeoutError("boom"))
    assert await send_wecom_text(GOOD_WEBHOOK, "hello") is False
    assert len(calls) == 1


@pytest.mark.parametrize("redis_flag", [True, False])
async def test_run_without_redis_and_none_asset_no_raise(redis_flag):
    """边界:redis=None(F8 降级路径)与坏 asset id 都不抛。"""
    fake = FakeRedis() if redis_flag else None
    await run_upload_alert_bg(str(uuid.uuid4()), redis_client=fake)  # 静默
