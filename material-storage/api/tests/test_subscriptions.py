"""项目订阅 CRUD 集成测试 — /api/v1/subscriptions(跑在 ms-api 容器里)。

需求依据:`docs/qdev/2026-12-03-project-subscription-notify.md`(§5 契约 /
§8 后端 1-6、10):GET 倒序含项目名(F1);POST 批量拆行、重复 409、上限
409、422 全分支(F2/F3/F6);PATCH 仅本人 + webhook 保留(F4);DELETE
仅本人 204(F5);404 反探测 + 系统 admin 直通(F7);迁移冒烟(10)。

前置(同 test_project_pins.py):seed_demo_data 已跑、OpenFGA 已 push、env=dev。
清理:按本用例项目 id 精确退订(绝不按用户全量退订,P1)+ 项目 API 逻辑删。
"""

from __future__ import annotations

import uuid
import warnings

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text, update

from app.db.session import get_sessionmaker
from app.db.tables import Organization, Project, ProjectSubscription
from app.main import create_app

# seed 写死的真 user(同 test_project_pins.py)
EVAN_ID = "3f1b659e-9ef1-4e65-aa03-4407ad7bcfc4"

# 企微官方域名合法 webhook(正则样例,不实际发消息)
GOOD_WEBHOOK = (
    "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
    "?key=12345678-1234-1234-1234-123456789abc"
)


@pytest.fixture(scope="session")
async def app_with_lifespan():
    app = create_app()
    async with app.router.lifespan_context(app):  # type: ignore[attr-defined]
        yield app


@pytest.fixture(scope="session")
async def client(app_with_lifespan):
    transport = ASGITransport(app=app_with_lifespan)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


def _h(user_id: str) -> dict[str, str]:
    return {"X-User-Id": user_id}


def _uniq(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def _project_code() -> str:
    """项目 code 唯一(projects_code_key;pattern ^[a-z0-9][a-z0-9\\-]*$)。"""
    return f"sub-{uuid.uuid4().hex[:12]}"


# ─── 测试内现建辅助(用户/项目一律测试内现建,照 test_project_pins.py)───────
async def _create_user(client: AsyncClient, prefix: str = "sub_user") -> str:
    uname = _uniq(prefix)
    r = await client.post(
        "/api/v1/admin/directory/users",
        json={"username": uname, "name": f"Sub {prefix}"},
        headers=_h(EVAN_ID),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _create_project(
    client: AsyncClient,
    *,
    admin_uid: str = EVAN_ID,
    name: str | None = None,
    grants: list[dict] | None = None,
) -> dict:
    """EVAN(系统 admin)现建项目 → ProjectOut dict(默认 private)。"""
    body: dict = {
        "code": _project_code(),
        "name": name or _uniq("订阅项目"),
        "minio_bucket": "ms-dev",
        "admin_user_id": admin_uid,
    }
    if grants:
        body["initial_grants"] = grants
    r = await client.post("/api/v1/projects", json=body, headers=_h(EVAN_ID))
    assert r.status_code == 201, r.text
    return r.json()


def _grant_viewer(uid: str) -> list[dict]:
    return [{"kind": "user", "id": uid, "roles": ["viewer"]}]


async def _sub_post(
    client: AsyncClient, uid: str, project_ids: list[str], channels: list[str],
    webhook: str | None = None,
):
    return await client.post(
        "/api/v1/subscriptions",
        json={
            "project_ids": project_ids, "channels": channels,
            **({"wecom_webhook": webhook} if webhook is not None else {}),
        },
        headers=_h(uid),
    )


async def _sub_list(client: AsyncClient, uid: str) -> list[dict]:
    r = await client.get("/api/v1/subscriptions", headers=_h(uid))
    assert r.status_code == 200, r.text
    return list(r.json())


async def _sub_delete(client: AsyncClient, uid: str, sub_id: str):
    return await client.delete(f"/api/v1/subscriptions/{sub_id}", headers=_h(uid))


async def _cleanup_subscriptions(
    client: AsyncClient, uid: str, project_ids: list[str] | tuple[str, ...],
) -> None:
    """收尾:退订 uid 在本用例自建项目上的订阅(按 project_id 精确过滤)。
    **绝不按用户全量退订**(EVAN 是真实账号,全量退订会连坐删冒烟真数据,
    P1 实测);失败吞掉,项目删行 CASCADE 兜底。
    """
    try:
        want = set(project_ids)
        for sub in await _sub_list(client, uid):
            if sub["project_id"] not in want:
                continue
            r = await _sub_delete(client, uid, sub["id"])
            assert r.status_code in (204, 404), r.text
    except Exception as e:
        warnings.warn(f"cleanup subscriptions user={uid} failed: {e}", stacklevel=2)


async def _soft_delete_project(client: AsyncClient, pid: str) -> None:
    """收尾:逻辑删除自建项目(已删除 404 视为成功;照 test_project_pins 惯例)。"""
    try:
        r = await client.delete(f"/api/v1/projects/{pid}", headers=_h(EVAN_ID))
        assert r.status_code in (200, 404), r.text
    except Exception as e:
        warnings.warn(f"soft delete project {pid} failed: {e}", stacklevel=2)


# ─── DB 直写辅助(上限测试批量造行,绕开 API/FGA 慢路径)───────────────────────
async def _insert_project_with_sub(uid: str, n: int) -> list[str]:
    """DB 直造 n 个项目 + n 条订阅行 → 项目 id 列表(F6 上限测试专用)。"""
    async with get_sessionmaker()() as db:
        org = (await db.execute(select(Organization).limit(1))).scalars().first()
        assert org is not None, "需要 default organization(seed 后必有)"
        projects = [
            Project(
                code=f"sublim-{uuid.uuid4().hex[:12]}", name=_uniq("上限项目"),
                minio_bucket="ms-dev", organization_id=org.id,
            )
            for _ in range(n)
        ]
        db.add_all(projects)
        await db.flush()
        db.add_all([
            ProjectSubscription(
                user_id=uuid.UUID(uid), project_id=p.id, channels=["app"],
            )
            for p in projects
        ])
        await db.commit()
        return [str(p.id) for p in projects]


async def _delete_projects_hard(pids: list[str]) -> None:
    """DB 直删批量项目(订阅行随 CASCADE 消失)。"""
    async with get_sessionmaker()() as db:
        for pid in pids:
            row = await db.get(Project, uuid.UUID(pid))
            if row is not None:
                await db.delete(row)
        await db.commit()


# ─── §8 测试 1:批量建行 / 同批重复 / 库内重复 / 上限 ─────────────────────────
async def test_post_batch_creates_two_rows(client):
    uid = await _create_user(client)
    p1 = await _create_project(client, grants=_grant_viewer(uid))
    p2 = await _create_project(client, grants=_grant_viewer(uid))
    try:
        r = await _sub_post(client, uid, [p1["id"], p2["id"]], ["app"])
        assert r.status_code == 201, r.text
        out = r.json()
        assert len(out) == 2
        names = {o["project_name"] for o in out}
        assert names == {p1["name"], p2["name"]}
        assert all(o["project_code"] in (p1["code"], p2["code"]) for o in out)
        assert all(o["channels"] == ["app"] for o in out)
        assert all(o["wecom_webhook"] is None for o in out)
        rows = await _sub_list(client, uid)
        assert {row["project_id"] for row in rows} == {p1["id"], p2["id"]}
    finally:
        await _cleanup_subscriptions(client, uid, (p1["id"], p2["id"]))
        await _soft_delete_project(client, p1["id"])
        await _soft_delete_project(client, p2["id"])


async def test_post_duplicate_409(client):
    uid = await _create_user(client)
    p1 = await _create_project(client, grants=_grant_viewer(uid))
    try:
        # 同批重复 → 409(列项目名;全部校验通过才落库 → 零残留)
        r = await _sub_post(client, uid, [p1["id"], p1["id"]], ["app"])
        assert r.status_code == 409, r.text
        assert p1["name"] in r.json()["detail"]
        assert await _sub_list(client, uid) == []
        # 与库内重复 → 409
        r = await _sub_post(client, uid, [p1["id"]], ["app"])
        assert r.status_code == 201, r.text
        r = await _sub_post(client, uid, [p1["id"]], ["app"])
        assert r.status_code == 409, r.text
        assert p1["name"] in r.json()["detail"]
    finally:
        await _cleanup_subscriptions(client, uid, (p1["id"],))
        await _soft_delete_project(client, p1["id"])


async def test_post_limit_409(client):
    uid = await _create_user(client)
    pids = await _insert_project_with_sub(uid, 100)  # 直接 100 条(上限值)
    p1 = await _create_project(client, grants=_grant_viewer(uid))
    try:
        r = await _sub_post(client, uid, [p1["id"]], ["app"])
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == "subscription limit exceeded"  # F6/D8
    finally:
        # filler 订阅行随 _delete_projects_hard 的 CASCADE 消失,不逐条 API 退订
        await _cleanup_subscriptions(client, uid, (p1["id"],))
        await _soft_delete_project(client, p1["id"])
        await _delete_projects_hard(pids)


# ─── §8 测试 2:404 反探测 / 系统 admin 直通 / public 可见 ────────────────────
async def test_post_404_anti_probe(client):
    uid = await _create_user(client)
    p1 = await _create_project(client)  # private,EVAN 的项目,uid 无授权
    p2 = await _create_project(client, grants=_grant_viewer(uid))  # uid 可见
    try:
        # 不可见项目 → 404 反探测(不区分不存在)
        r = await _sub_post(client, uid, [p1["id"]], ["app"])
        assert r.status_code == 404, r.text
        assert r.json()["detail"] == "project not found"
        # 不存在 UUID → 404
        r = await _sub_post(client, uid, [str(uuid.uuid4())], ["app"])
        assert r.status_code == 404, r.text
        # 已软删项目 404(用 uid 可见的 p2:订阅成功 → 删项目 → 重订 404)
        r = await _sub_post(client, uid, [p2["id"]], ["app"])
        assert r.status_code == 201, r.text
        await _cleanup_subscriptions(client, uid, (p2["id"],))
        await _soft_delete_project(client, p2["id"])
        r = await _sub_post(client, uid, [p2["id"]], ["app"])
        assert r.status_code == 404, r.text
    finally:
        await _cleanup_subscriptions(client, uid, (p2["id"],))
        await _soft_delete_project(client, p1["id"])
        await _soft_delete_project(client, p2["id"])


async def test_post_admin_bypass_and_public_visible(client):
    uid = await _create_user(client)
    # p1:uid 的 private 项目(admin_user_id=uid,EVAN 无 FGA tuple 但系统 admin 直通);
    # p2:EVAN 的 private 项目改 public → uid 零授权也可订阅
    p1 = await _create_project(client, admin_uid=uid, grants=_grant_viewer(uid))
    p2 = await _create_project(client)
    try:
        r = await _sub_post(client, EVAN_ID, [p1["id"]], ["app"])
        assert r.status_code == 201, r.text
        async with get_sessionmaker()() as db:
            row = await db.get(Project, uuid.UUID(p2["id"]))
            row.visibility = "public"
            await db.commit()
        r = await _sub_post(client, uid, [p2["id"]], ["app"])
        assert r.status_code == 201, r.text
    finally:
        # 只清本用例自建项目的订阅;EVAN 是真实账号,绝不按用户全量退订(P1)
        await _cleanup_subscriptions(client, EVAN_ID, (p1["id"],))
        await _cleanup_subscriptions(client, uid, (p2["id"],))
        await _soft_delete_project(client, p1["id"])
        await _soft_delete_project(client, p2["id"])


# ─── §8 测试 3:422 全分支 ────────────────────────────────────────────────────
async def test_post_422_all_branches(client):
    uid = await _create_user(client)
    p1 = await _create_project(client, grants=_grant_viewer(uid))
    try:
        # channels 空(空数组)
        r = await _sub_post(client, uid, [p1["id"]], [])
        assert r.status_code == 422, r.text
        # channels 非法值
        r = await _sub_post(client, uid, [p1["id"]], ["sms"])
        assert r.status_code == 422, r.text
        # wecom 缺 webhook
        r = await _sub_post(client, uid, [p1["id"]], ["wecom"])
        assert r.status_code == 422, r.text
        # webhook 格式错
        r = await _sub_post(
            client, uid, [p1["id"]], ["wecom"],
            webhook="https://evil.example.com/cgi-bin/webhook/send?key=abc",
        )
        assert r.status_code == 422, r.text
        # webhook 尾部带 \n($ 允许串尾换行前匹配,须 422 拒收)
        r = await _sub_post(
            client, uid, [p1["id"]], ["wecom"],
            webhook=GOOD_WEBHOOK + "\n",
        )
        assert r.status_code == 422, r.text
        # 有 webhook 但 channels 不含 wecom
        r = await _sub_post(
            client, uid, [p1["id"]], ["app"], webhook=GOOD_WEBHOOK,
        )
        assert r.status_code == 422, r.text
        assert await _sub_list(client, uid) == []  # 422 后零落库
    finally:
        await _soft_delete_project(client, p1["id"])


# ─── §8 测试 4:PATCH 语义 ────────────────────────────────────────────────────
async def test_patch_own_and_webhook_retention(client):
    uid = await _create_user(client)
    other = await _create_user(client)
    p1 = await _create_project(client, grants=_grant_viewer(uid))
    try:
        r = await _sub_post(client, uid, [p1["id"]], ["app"])
        assert r.status_code == 201, r.text
        sub_id = r.json()[0]["id"]

        # 他人 PATCH → 404(反探测)
        r = await client.patch(
            f"/api/v1/subscriptions/{sub_id}",
            json={"channels": ["wecom"]}, headers=_h(other),
        )
        assert r.status_code == 404, r.text

        # 本人改 wecom 必须带合法 webhook
        r = await client.patch(
            f"/api/v1/subscriptions/{sub_id}",
            json={"channels": ["wecom"], "wecom_webhook": GOOD_WEBHOOK},
            headers=_h(uid))
        assert r.status_code == 200, r.text
        assert r.json()["channels"] == ["wecom"]
        assert r.json()["wecom_webhook"] == GOOD_WEBHOOK

        # channels 去掉 wecom → webhook **保留**(§8 测试 4)
        r = await client.patch(
            f"/api/v1/subscriptions/{sub_id}",
            json={"channels": ["app"]},
            headers=_h(uid),
        )
        assert r.status_code == 200, r.text
        assert r.json()["channels"] == ["app"]
        assert r.json()["wecom_webhook"] == GOOD_WEBHOOK

        # 只改 wecom_webhook(channels 仍含 wecom 场景回填后再验)
        r = await client.patch(
            f"/api/v1/subscriptions/{sub_id}",
            json={"channels": ["wecom"]},  # 库内已有 webhook → 通过
            headers=_h(uid),
        )
        assert r.status_code == 200, r.text
        alt_hook = ("https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
                    "?key=abcdefab-1234-1234-1234-abcdefabcdef")
        r = await client.patch(
            f"/api/v1/subscriptions/{sub_id}", json={"wecom_webhook": alt_hook},
            headers=_h(uid),
        )
        assert r.status_code == 200, r.text
        assert r.json()["wecom_webhook"].endswith("abcdefabcdef")

        # 空 body → 422(至少一项)
        r = await client.patch(
            f"/api/v1/subscriptions/{sub_id}", json={}, headers=_h(uid))
        assert r.status_code == 422, r.text

        # wecom 缺 webhook(全链路都无 webhook)→ 422
        async with get_sessionmaker()() as db:
            await db.execute(
                update(ProjectSubscription)
                .where(ProjectSubscription.id == uuid.UUID(sub_id))
                .values(wecom_webhook=None),
            )
            await db.commit()
        r = await client.patch(
            f"/api/v1/subscriptions/{sub_id}",
            json={"channels": ["wecom"]},
            headers=_h(uid),
        )
        assert r.status_code == 422, r.text

        # 不存在的订阅 id → 404
        r = await client.patch(
            f"/api/v1/subscriptions/{uuid.uuid4()}",
            json={"channels": ["app"]}, headers=_h(uid),
        )
        assert r.status_code == 404, r.text
    finally:
        await _cleanup_subscriptions(client, uid, (p1["id"],))
        await _soft_delete_project(client, p1["id"])


# ─── §8 测试 5:DELETE ────────────────────────────────────────────────────────
async def test_delete_own_204_and_other_404(client):
    uid = await _create_user(client)
    other = await _create_user(client)
    p1 = await _create_project(client, grants=_grant_viewer(uid))
    try:
        r = await _sub_post(client, uid, [p1["id"]], ["app"])
        assert r.status_code == 201, r.text
        sub_id = r.json()[0]["id"]
        # 他人删 → 404
        r = await _sub_delete(client, other, sub_id)
        assert r.status_code == 404, r.text
        # 本人删 → 204 + 行消失
        r = await _sub_delete(client, uid, sub_id)
        assert r.status_code == 204, r.text
        assert await _sub_list(client, uid) == []
        # 重复删 → 404
        r = await _sub_delete(client, uid, sub_id)
        assert r.status_code == 404, r.text
    finally:
        await _cleanup_subscriptions(client, uid, (p1["id"],))
        await _soft_delete_project(client, p1["id"])


# ─── §8 测试 6:GET 只含本人、倒序、含项目名/code ─────────────────────────────
async def test_get_only_own_and_desc_order(client):
    uid = await _create_user(client)
    other = await _create_user(client)
    p1 = await _create_project(client, grants=_grant_viewer(uid))
    p2 = await _create_project(client, grants=_grant_viewer(uid))
    p3 = await _create_project(client, grants=_grant_viewer(uid))
    try:
        # 分三次 POST(独立事务,created_at 可区分)
        for pid in (p1["id"], p2["id"], p3["id"]):
            r = await _sub_post(client, uid, [pid], ["app"])
            assert r.status_code == 201, r.text
        rows = await _sub_list(client, uid)
        assert len(rows) == 3
        # 倒序(F1):后创建的在前
        assert [row["project_id"] for row in rows] == [p3["id"], p2["id"], p1["id"]]
        created = [row["created_at"] for row in rows]
        assert created == sorted(created, reverse=True)
        assert {row["project_name"] for row in rows} == {p1["name"], p2["name"], p3["name"]}
        assert all(row["project_code"] for row in rows)
        # other 只看到自己的(空)
        assert await _sub_list(client, other) == []
    finally:
        await _cleanup_subscriptions(client, uid, (p1["id"], p2["id"], p3["id"]))
        for pid in (p1["id"], p2["id"], p3["id"]):
            await _soft_delete_project(client, pid)


# ─── §8 测试 10:迁移冒烟(建表 + 唯一约束/索引真实存在)───────────────────────
def test_project_subscription_model_metadata() -> None:
    """ORM 元数据:列/约束/索引齐全(照 test_db_schema 惯例的模型侧断言)。"""
    cols = ProjectSubscription.__table__.c
    assert cols.user_id.nullable is False
    assert cols.project_id.nullable is False
    assert cols.wecom_webhook.nullable is True
    assert cols.channels.nullable is False
    constraints = {c.name for c in ProjectSubscription.__table__.constraints}
    assert "uq_project_subscriptions_user_project" in constraints
    assert "ix_project_subscriptions_project_id" in {
        i.name for i in ProjectSubscription.__table__.indexes
    }
    fks = {fk.parent.name: fk for fk in ProjectSubscription.__table__.foreign_keys}
    assert fks["user_id"].ondelete == "CASCADE"
    assert fks["project_id"].ondelete == "CASCADE"


async def test_project_subscriptions_schema_live() -> None:
    """§8 测试 10:live db —— 唯一约束(contype='u')与 project_id 索引真实存在。

    需要 alembic upgrade head 后的容器 PG;本机无 DB 自动 skip
    (照 test_db_schema.test_live_db_unique_constraints_on_local_identity 惯例)。
    """
    import pytest

    try:
        async with get_sessionmaker()() as db:
            uniques = set((await db.execute(text(
                "SELECT conname FROM pg_constraint"
                " WHERE conrelid = 'project_subscriptions'::regclass AND contype = 'u'",
            ))).scalars().all())
            indexes = set((await db.execute(text(
                "SELECT indexname FROM pg_indexes"
                " WHERE tablename = 'project_subscriptions'",
            ))).scalars().all())
    except Exception as e:  # 环境不可用 → skip(连接拒绝 / 无 docker 等)
        pytest.skip(f"需要可连的 PG(容器测试): {e}")
    assert "uq_project_subscriptions_user_project" in uniques, (
        f"缺 uq_project_subscriptions_user_project,实际: {uniques}"
    )
    assert "ix_project_subscriptions_project_id" in indexes, (
        f"缺 ix_project_subscriptions_project_id,实际: {indexes}"
    )
