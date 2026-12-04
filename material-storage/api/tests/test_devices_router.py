"""推送设备 token router 单测 — 不连 DB(2026-12-04,iOS APNs 系统推送)。

仿 test_notifications_router.py:FastAPI dependency_overrides 注入 stub db /
stub current user,覆盖 upsert 幂等 / 换账号归属 / 参数校验 422 / 未授权 401 /
DELETE 删行与 404 反探测。真 SQL(唯一约束 / CASCADE)由迁移与 e2e 覆盖。
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import IntegrityError

from app.db.session import get_db
from app.deps import CurrentUser, get_current_user
from app.routers import devices as mod

ME_ID = uuid.uuid4()
OTHER_ID = uuid.uuid4()


def make_row(
    user_id: uuid.UUID, token: str = "a" * 64, platform: str = "ios",
) -> SimpleNamespace:
    """push_device_tokens 行替身(id / 时间戳列 router 不触碰)。"""
    return SimpleNamespace(
        id=uuid.uuid4(), user_id=user_id, platform=platform, token=token,
    )


class StubDB:
    """最小 async db 替身:execute 真按 stmt 编译参数过滤 rows(SQL 语义)。

    - add → pending,commit → 落 rows(仿 session);rollback 丢 pending;
    - fail_next_commit + race_row 模拟并发双上报:commit 抛 IntegrityError,
      同时「对端请求」的行先落库(唯一约束胜者),回滚后重查能查到;
    - delete 立即移除行(断言用)。
    """

    def __init__(self, rows: list[SimpleNamespace] | None = None) -> None:
        self.rows: list[SimpleNamespace] = list(rows or [])
        self.pending: list[SimpleNamespace] = []
        self.commits = 0
        self.rollbacks = 0
        self.deleted: list[SimpleNamespace] = []
        self.fail_next_commit: Exception | None = None
        self.race_row: SimpleNamespace | None = None

    def add(self, obj: SimpleNamespace) -> None:
        self.pending.append(obj)

    async def commit(self) -> None:
        if self.fail_next_commit is not None:
            err, self.fail_next_commit = self.fail_next_commit, None
            if self.race_row is not None:
                self.rows.append(self.race_row)  # 并发胜者已提交
            raise err
        self.rows.extend(self.pending)
        self.pending.clear()
        self.commits += 1

    async def rollback(self) -> None:
        self.pending.clear()
        self.rollbacks += 1

    async def delete(self, obj: SimpleNamespace) -> None:
        self.deleted.append(obj)
        if obj in self.rows:
            self.rows.remove(obj)

    async def execute(self, stmt: object) -> SimpleNamespace:
        # 编译 select 取绑定参数(platform_1 / token_1 / user_id_1)真过滤
        params = stmt.compile().params  # type: ignore[attr-defined]
        matched = [
            r for r in self.rows
            if r.platform == params.get("platform_1", r.platform)
            and r.token == params.get("token_1", r.token)
            and ("user_id_1" not in params or r.user_id == params["user_id_1"])
        ]
        return SimpleNamespace(
            scalar_one_or_none=lambda: matched[0] if matched else None,
        )


def make_client(db: StubDB) -> AsyncClient:
    app = FastAPI()
    app.include_router(mod.router, prefix="/api/v1/devices")

    async def override_db():
        yield db

    async def override_user():
        return CurrentUser(id=ME_ID, name="测试")

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# ─── POST /push-token:upsert ─────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_register_creates_row() -> None:
    db = StubDB()
    async with make_client(db) as ac:
        resp = await ac.post(
            "/api/v1/devices/push-token", json={"platform": "ios", "token": "a" * 64},
        )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert len(db.rows) == 1
    row = db.rows[0]
    assert row.user_id == ME_ID and row.platform == "ios" and row.token == "a" * 64
    assert db.commits == 1


@pytest.mark.asyncio
async def test_register_idempotent_two_posts_single_row() -> None:
    db = StubDB()
    async with make_client(db) as ac:
        for _ in range(2):
            resp = await ac.post(
                "/api/v1/devices/push-token", json={"platform": "ios", "token": "a" * 64},
            )
            assert resp.status_code == 200
    assert len(db.rows) == 1
    assert db.rows[0].user_id == ME_ID


@pytest.mark.asyncio
async def test_register_existing_token_reassigns_to_current_user() -> None:
    """同设备换账号登录:token 归属跟随最后上报者(upsert 判据 = platform+token)。"""
    old = make_row(OTHER_ID, token="a" * 64)
    db = StubDB([old])
    async with make_client(db) as ac:
        resp = await ac.post(
            "/api/v1/devices/push-token", json={"platform": "ios", "token": "a" * 64},
        )
    assert resp.status_code == 200
    assert len(db.rows) == 1
    assert db.rows[0] is old and old.user_id == ME_ID  # 换绑,不新插行


@pytest.mark.asyncio
async def test_register_unique_race_falls_back_to_update() -> None:
    """并发双上报撞唯一约束:commit 抛 IntegrityError → 回滚重查 → 更新归属。"""
    db = StubDB()
    db.fail_next_commit = IntegrityError("dup", None, Exception("uq_platform_token"))
    db.race_row = make_row(OTHER_ID, token="a" * 64)  # 模拟并发胜者已提交
    async with make_client(db) as ac:
        resp = await ac.post(
            "/api/v1/devices/push-token", json={"platform": "ios", "token": "a" * 64},
        )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert db.rollbacks == 1
    assert len(db.rows) == 1 and db.rows[0].user_id == ME_ID  # 并发行被换绑


@pytest.mark.asyncio
async def test_register_invalid_platform_422() -> None:
    async with make_client(StubDB()) as ac:
        resp = await ac.post(
            "/api/v1/devices/push-token", json={"platform": "android", "token": "a" * 64},
        )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_register_token_too_long_422() -> None:
    async with make_client(StubDB()) as ac:
        resp = await ac.post(
            "/api/v1/devices/push-token", json={"platform": "ios", "token": "a" * 257},
        )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_register_empty_token_422() -> None:
    async with make_client(StubDB()) as ac:
        resp = await ac.post(
            "/api/v1/devices/push-token", json={"platform": "ios", "token": ""},
        )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_register_requires_auth() -> None:
    """未认证 → 401(get_current_user 依赖抛 401,照 notifications 样板)。"""
    app = FastAPI()
    app.include_router(mod.router, prefix="/api/v1/devices")
    # get_current_user 未认证路径会 touch request.app.state.auth(无 cookie 时不调用其方法)
    app.state.auth = SimpleNamespace()  # type: ignore[attr-defined]

    async def override_db():
        yield StubDB()

    app.dependency_overrides[get_db] = override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp = await ac.post(
            "/api/v1/devices/push-token", json={"platform": "ios", "token": "a" * 64},
        )
    assert resp.status_code == 401


# ─── DELETE /push-token:注销(404 反探测)────────────────────────────────────
@pytest.mark.asyncio
async def test_delete_removes_own_row() -> None:
    row = make_row(ME_ID, token="a" * 64)
    db = StubDB([row])
    async with make_client(db) as ac:
        resp = await ac.request(
            "DELETE", "/api/v1/devices/push-token",
            json={"platform": "ios", "token": "a" * 64},
        )
    assert resp.status_code == 204
    assert db.rows == [] and db.deleted == [row]
    assert db.commits == 1


@pytest.mark.asyncio
async def test_delete_other_users_token_404() -> None:
    """非本人的 token 查不到 → 404(反探测,不区分不存在与无权)。"""
    db = StubDB([make_row(OTHER_ID, token="a" * 64)])
    async with make_client(db) as ac:
        resp = await ac.request(
            "DELETE", "/api/v1/devices/push-token",
            json={"platform": "ios", "token": "a" * 64},
        )
    assert resp.status_code == 404
    assert db.rows != [] and db.deleted == []  # 行保留


@pytest.mark.asyncio
async def test_delete_missing_token_404() -> None:
    async with make_client(StubDB()) as ac:
        resp = await ac.request(
            "DELETE", "/api/v1/devices/push-token",
            json={"platform": "ios", "token": "a" * 64},
        )
    assert resp.status_code == 404
