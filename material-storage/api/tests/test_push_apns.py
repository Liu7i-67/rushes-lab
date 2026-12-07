"""iOS APNs 推送服务单测 — 不连 APNs(2026-12-04)。

策略:monkeypatch ``push_apns._get_apns_client`` 注入 stub client(记录
NotificationRequest / 按脚本回放 NotificationResult),真 `NotificationResult`
来自 aioapns(is_successful 语义不被测替身伪造);monkeypatch
``push_apns.get_settings`` 控制开关。覆盖:payload 结构 / body 截断 / badge
未读数同步(显式直用 / 无 token 短路 / 查库失败降级)/ 410 Unregistered 删
token / 异常不抛返回计数 / 未配置 no-op 不触 client / 懒单例构造参数与复用 /
create_notification 钩子在 send_email=False 时仍扇出。
"""
from __future__ import annotations

import base64
import uuid
from types import SimpleNamespace

import pytest
from aioapns import PushType
from aioapns.common import NotificationResult

import app.services.notifications as ns
from app.services import push_apns
from app.settings import Settings

# ─── helpers ──────────────────────────────────────────────────────────────────
_DUMMY_PEM = (
    "-----BEGIN PRIVATE KEY-----\nMIGgFAKFCsmivetestkeycontent==\n"
    "-----END PRIVATE KEY-----\n"
)
_DUMMY_PEM_B64 = base64.b64encode(_DUMMY_PEM.encode()).decode()


def mk_settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "env": "test",
        "db_url": "postgresql+asyncpg://u:p@localhost/db",
        "redis_url": "redis://localhost:6379/0",
        "minio_endpoint_internal": "http://minio:9000",
        "minio_endpoint_public": "http://localhost:9000",
        "minio_access_key": "k",
        "minio_secret_key": "s",
        "openfga_api_url": "http://openfga:8080",
        "openfga_store_id": "01TEST",
        "web_app_base_url": "http://localhost/ms-static/web/",
        "session_jwt_secret": "test-secret",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def apns_settings(**overrides: object) -> Settings:
    return mk_settings(
        apns_key_id="KEY123", apns_team_id="TEAM1", apns_bundle_id="com.example.app",
        apns_key_p8_b64=_DUMMY_PEM_B64, **overrides,
    )


def token_row(token: str) -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), user_id=uuid.uuid4(), platform="ios", token=token)


class StubDB:
    """最小 async db 替身:第 1 次 execute 返 token 行,第 2 次返未读数;
    delete/commit 记录;fail_unread=True 时第 2 次查库抛异常(降级用例)。"""

    def __init__(
        self,
        tokens: list[SimpleNamespace],
        unread_count: int = 1,
        fail_unread: bool = False,
    ) -> None:
        self.execute_rows = list(tokens)
        self.unread_count = unread_count
        self.fail_unread = fail_unread
        self.deleted: list[SimpleNamespace] = []
        self.commits = 0
        self.execute_calls = 0

    async def execute(self, _stmt: object) -> SimpleNamespace:
        self.execute_calls += 1
        if self.execute_calls >= 2:
            if self.fail_unread:
                raise RuntimeError("unread query boom")
            return SimpleNamespace(scalar_one=lambda: self.unread_count)
        return SimpleNamespace(
            scalars=lambda: SimpleNamespace(all=lambda: list(self.execute_rows)),
        )

    async def delete(self, obj: SimpleNamespace) -> None:
        self.deleted.append(obj)

    async def commit(self) -> None:
        self.commits += 1


class StubClient:
    """aioapns.APNs 替身:记录请求,按脚本回放结果(results 循环复用末项)。"""

    def __init__(self, results: list[NotificationResult | Exception]) -> None:
        self.results = list(results)
        self.requests: list[object] = []

    async def send_notification(self, request: object) -> NotificationResult:
        self.requests.append(request)
        item = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, NotificationResult)
        return item


def install(
    monkeypatch: pytest.MonkeyPatch, client: StubClient, settings: Settings,
) -> None:
    monkeypatch.setattr(push_apns, "get_settings", lambda: settings)
    monkeypatch.setattr(push_apns, "_get_apns_client", lambda _s: client)


OK = NotificationResult(notification_id="n1", status="200")
GONE = NotificationResult(notification_id="n2", status="410", description="Unregistered")
REJECTED = NotificationResult(notification_id="n3", status="400", description="BadTopic")


# ─── 未配置 = no-op ───────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_send_noop_when_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    def _must_not_build(_s: object) -> object:
        raise AssertionError("未配置时不应构造 client")

    monkeypatch.setattr(push_apns, "_get_apns_client", _must_not_build)
    monkeypatch.setattr(push_apns, "get_settings", lambda: mk_settings())
    db = StubDB([token_row("a" * 64)])

    sent = await push_apns.send_to_user(
        db, user_id=uuid.uuid4(), kind="upload_alert", title="t", body="b",
    )
    assert sent == 0
    assert db.execute_calls == 0  # 开关判在查库之前


# ─── payload 结构 ─────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_payload_structure_with_link(monkeypatch: pytest.MonkeyPatch) -> None:
    client = StubClient([OK])
    install(monkeypatch, client, apns_settings())
    uid = uuid.uuid4()
    db = StubDB([token_row("a" * 64)], unread_count=3)

    sent = await push_apns.send_to_user(
        db, user_id=uid, kind="upload_alert", title="有新素材",
        body="患者原片已上传", link="https://h/ms-static/web/projects/p",
    )
    assert sent == 1
    assert len(client.requests) == 1
    req = client.requests[0]
    # push_type 显式 alert(2026-12-04 hardening):缺省不发 apns-push-type
    # header,Apple iOS 13+ 规范可能延迟/丢弃
    assert req.push_type == PushType.ALERT  # type: ignore[attr-defined]
    msg = req.message  # type: ignore[attr-defined]
    assert msg["aps"]["alert"] == {"title": "有新素材", "body": "患者原片已上传"}
    assert msg["aps"]["sound"] == "default"
    assert msg["aps"]["thread-id"] == "upload_alert"
    assert msg["aps"]["badge"] == 3  # 未显式传 badge → 查库补真实未读数
    assert msg["kind"] == "upload_alert"
    assert msg["link"] == "https://h/ms-static/web/projects/p"


@pytest.mark.asyncio
async def test_payload_no_link_and_body_truncated(monkeypatch: pytest.MonkeyPatch) -> None:
    client = StubClient([OK])
    install(monkeypatch, client, apns_settings())
    db = StubDB([token_row("a" * 64)])

    await push_apns.send_to_user(
        db, user_id=uuid.uuid4(), kind="approval_pending",
        title="t", body="x" * 400, link=None,
    )
    msg = client.requests[0].message  # type: ignore[attr-defined]
    assert "link" not in msg  # link 非必填,无则不塞 custom
    assert len(msg["aps"]["alert"]["body"]) == 300  # 截断防超 4KB payload


# ─── badge 同步(未读数 / 显式 / 降级)────────────────────────────────────────
@pytest.mark.asyncio
async def test_explicit_badge_no_extra_query_and_negative_clamped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """显式 badge 直用(0 合法)且不再查未读数;负数 clamp 到 0。"""
    client = StubClient([OK])
    install(monkeypatch, client, apns_settings())
    db = StubDB([token_row("a" * 64)])

    sent = await push_apns.send_to_user(
        db, user_id=uuid.uuid4(), kind="upload_alert", title="t", badge=0,
    )
    assert sent == 1
    msg = client.requests[0].message  # type: ignore[attr-defined]
    assert msg["aps"]["badge"] == 0  # badge=0 是合法值(清角标),不按缺省跳过
    assert db.execute_calls == 1  # 显式传入 → 不产生查未读数的第 2 次 execute

    client2 = StubClient([OK])
    install(monkeypatch, client2, apns_settings())
    db2 = StubDB([token_row("b" * 64)])
    await push_apns.send_to_user(
        db2, user_id=uuid.uuid4(), kind="upload_alert", title="t", badge=-2,
    )
    msg2 = client2.requests[0].message  # type: ignore[attr-defined]
    assert msg2["aps"]["badge"] == 0  # 负数 clamp 0


@pytest.mark.asyncio
async def test_no_ios_token_skips_unread_query(monkeypatch: pytest.MonkeyPatch) -> None:
    """无 iOS token 短路返回 0,不产生查未读数的第 2 次 execute。"""
    client = StubClient([OK])
    install(monkeypatch, client, apns_settings())
    db = StubDB([], unread_count=5)

    sent = await push_apns.send_to_user(
        db, user_id=uuid.uuid4(), kind="upload_alert", title="t",
    )
    assert sent == 0
    assert db.execute_calls == 1  # 只查 token,未查未读数


@pytest.mark.asyncio
async def test_unread_query_failure_degrades_without_badge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """查未读数失败 → 降级不写 aps.badge,推送照常发出(best-effort)。"""
    client = StubClient([OK])
    install(monkeypatch, client, apns_settings())
    db = StubDB([token_row("a" * 64)], fail_unread=True)

    sent = await push_apns.send_to_user(
        db, user_id=uuid.uuid4(), kind="upload_alert", title="t",
    )
    assert sent == 1  # 计数查询异常不拦推送
    msg = client.requests[0].message  # type: ignore[attr-defined]
    assert "badge" not in msg["aps"]


# ─── 410 / Unregistered → 删 token ────────────────────────────────────────────
@pytest.mark.asyncio
async def test_unregistered_token_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    live, dead = token_row("a" * 64), token_row("b" * 64)
    client = StubClient([OK, GONE])
    install(monkeypatch, client, apns_settings())
    db = StubDB([live, dead])

    sent = await push_apns.send_to_user(
        db, user_id=live.user_id, kind="upload_alert", title="t",
    )
    assert sent == 1  # 只有 live token 计成功
    assert db.deleted == [dead]  # 410 行被顺手清理
    assert db.commits == 1


@pytest.mark.asyncio
async def test_reason_unregistered_also_removes(monkeypatch: pytest.MonkeyPatch) -> None:
    """reason=Unregistered 但状态码非 410 的兜底分支同样清理。"""
    weird = NotificationResult(notification_id="n4", status="400", description="Unregistered")
    dead = token_row("b" * 64)
    client = StubClient([weird])
    install(monkeypatch, client, apns_settings())
    db = StubDB([dead])

    sent = await push_apns.send_to_user(
        db, user_id=dead.user_id, kind="upload_alert", title="t",
    )
    assert sent == 0 and db.deleted == [dead]


@pytest.mark.asyncio
async def test_rejected_status_keeps_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """业务性失败(如 400 BadTopic)不计成功也不删 token。"""
    row = token_row("a" * 64)
    client = StubClient([REJECTED])
    install(monkeypatch, client, apns_settings())
    db = StubDB([row])

    sent = await push_apns.send_to_user(
        db, user_id=row.user_id, kind="upload_alert", title="t",
    )
    assert sent == 0
    assert db.deleted == [] and db.commits == 0


# ─── 异常不抛(best-effort)───────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_send_exception_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    row = token_row("a" * 64)
    client = StubClient([ConnectionResetError("boom")])
    install(monkeypatch, client, apns_settings())
    db = StubDB([row])

    sent = await push_apns.send_to_user(
        db, user_id=row.user_id, kind="upload_alert", title="t",
    )
    assert sent == 0  # 不抛,仅 log.warning(带异常类型名)


@pytest.mark.asyncio
async def test_cleanup_commit_failure_does_not_lose_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """删死 token 的 commit 失败只 log,不影响已计成功的返回值。"""
    live, dead = token_row("a" * 64), token_row("b" * 64)
    client = StubClient([OK, GONE])
    install(monkeypatch, client, apns_settings())

    class FlakyDB(StubDB):
        async def commit(self) -> None:
            self.commits += 1
            raise RuntimeError("db gone")

    db = FlakyDB([live, dead])
    sent = await push_apns.send_to_user(
        db, user_id=live.user_id, kind="upload_alert", title="t",
    )
    assert sent == 1


# ─── 懒单例:构造参数与复用 ───────────────────────────────────────────────────
def test_get_apns_client_builds_once_with_kwargs(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[dict[str, object]] = []

    class FakeAPNs:
        def __init__(self, **kw: object) -> None:
            created.append(kw)
            self.sentinel = object()

    # 懒 import 钉子:_get_apns_client 函数内 from aioapns import APNs,
    # 打桩点=aioapns 模块属性(打 push_apns.APNs 已无效——顶层不再 import)
    import aioapns

    monkeypatch.setattr(aioapns, "APNs", FakeAPNs)
    monkeypatch.setattr(push_apns, "_apns_client", None)  # monkeypatch 会还原 None
    settings = apns_settings(apns_use_sandbox=True)

    c1 = push_apns._get_apns_client(settings)
    c2 = push_apns._get_apns_client(settings)

    assert c1 is c2 and len(created) == 1  # 进程级懒单例,二次调用不重建
    kw = created[0]
    assert kw["key"] == _DUMMY_PEM  # b64 解码后直接传 PEM 内容(PyJWT 不收路径)
    assert kw["key_id"] == "KEY123"
    assert kw["team_id"] == "TEAM1"
    assert kw["topic"] == "com.example.app"  # bundle_id 即 APNs topic
    assert kw["use_sandbox"] is True


# ─── create_notification 钩子:push 与 email 解耦 ─────────────────────────────
@pytest.mark.asyncio
async def test_create_notification_pushes_even_when_email_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """send_email=False(upload_alert)不拦 push 扇出;push 异常不影响落库路径。"""
    pushed: list[dict[str, object]] = []

    async def fake_send(db: object, **kw: object) -> int:
        pushed.append(kw)
        return 0

    monkeypatch.setattr(push_apns, "send_to_user", fake_send)
    monkeypatch.setattr(ns, "get_settings", lambda: mk_settings())

    class _Db:
        def add(self, _o: object) -> None:
            return None

        async def commit(self) -> None:
            return None

    uid = uuid.uuid4()
    await ns.create_notification(
        _Db(), user_id=uid, kind=ns.KIND_UPLOAD_ALERT, title="t",
        body="b", link="l", send_email=False,
    )
    assert len(pushed) == 1
    assert pushed[0]["user_id"] == uid and pushed[0]["kind"] == ns.KIND_UPLOAD_ALERT
