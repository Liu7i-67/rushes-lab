"""文件数量统计端点集成测试 — GET /api/v1/admin/stats/assets(2026-12-03 包 C)。

唯一需求依据:docs/qdev/2026-12-03-asset-count-stats.md §7 测试功能点 1-8。
端点语义 = 上传统计的「无时间窗」变体(§5:无 date_from/date_to,不按 created_at
过滤 = 当前库存,含全部历史);守门与分类/行集合口径与 /api/v1/admin/stats/uploads
完全一致(D1/D3,§8)。fixture/造数/客户端手法逐字镜像 tests/test_upload_stats.py
与 test_upload_stats_perms.py;窗口语义用例不在此重复(见上述两文件)。

契约要点(§5):
  - GET /api/v1/admin/stats/assets?project_ids=<uuid 逗号串>,守门
    require_upload_stats_viewer(is_org_admin ∨ (stats_viewer ∧
    upload_stats_viewer),系统 admin 直通);project_ids 单参数逗号串,
    空串/缺省 = 全部;非法 UUID 422;>200 422(恰 200 放行);不可见/归档/
    软删/未知 id 静默丢弃(不 403 防探测)
  - 计数面无时间谓词:**任意 created_at(含 2020 年老资产)都计入** —— 与
    窗口版区分的核心断言;软删资产不计;归档/软删项目不进任何口径
  - rows = 项目宇宙零填充 ∪ folder 级 grant 补充行(有数即现);
    total = 四桶之和 ≡ count(*);summary = rows 逐列和;排序
    total desc → project_name asc

前置(同 test_upload_stats.py):seed 已跑(Evan = 真 user + org/system admin);
OpenFGA store/model 已 push(含三条 viewer relation,见 test_upload_stats.py:10-13
⚠️);env=dev(允许 X-User-Id 模拟身份)。
造数与隔离:asset 一律 DB 直插(presign PUT 容器内不通,同 test_upload_stats 先例),
created_at 全部落固定历史日期(2026-03-11 / 2020-01-01,本库其余资产 created_at≈
测试时刻,天然隔离),计数断言只打自建项目行 → 存量资产零污染;计数面走 folder 级
can_view(admin 直通),不触 asset#can_view → 直插不补 parent tuple;收尾 purge
资产 → 删夹 → 项目软删,组在 finally 删。
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app

EVAN_ID = "3f1b659e-9ef1-4e65-aa03-4407ad7bcfc4"  # seed:system admin(同既有测试)
URL = "/api/v1/admin/stats/assets"
CN_TZ = timezone(timedelta(hours=8))  # 固定 +08:00(同 test_upload_stats.py:59 先例)
D_OLD = date(2020, 1, 1)  # 「很老」资产日期:无时间窗必计入(窗口版按窗过滤必漏)
D_IN = date(2026, 3, 11)  # 其余夹具固定历史日期(同 test_upload_stats.py 惯例)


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
    """项目 code 唯一(projects_code_key);pattern 限 ^[a-z0-9][a-z0-9\\-]*$。"""
    return f"ast-{uuid.uuid4().hex[:12]}"


def _dt(d: date, h: int = 0, m: int = 0, s: int = 0) -> datetime:
    """上海时区(固定 +08:00)墙上时刻 → tz-aware datetime(镜像模板先例)。"""
    return datetime.combine(d, time(h, m, s), tzinfo=CN_TZ)


def _q(pids: str | list[str] | None = None) -> dict:
    """查询串构造:**无时间窗**,仅 project_ids 单参数逗号串(§5 契约,勿用重复参数形态)。"""
    p: dict = {}
    if pids is not None:
        p["project_ids"] = ",".join(pids) if isinstance(pids, list) else pids
    return p


def _row(body: dict, pid: str) -> dict | None:
    return next((r for r in body["rows"] if r["project_id"] == str(pid)), None)


async def _create_user(client: AsyncClient, prefix: str) -> str:
    """现建 active 本地用户 → users.id(无删除 API,唯一 marker 圈定不清理,先例同)。"""
    r = await client.post("/api/v1/admin/directory/users", json={
        "username": _uniq(prefix), "name": f"AST {prefix}",
    }, headers=_h(EVAN_ID))
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _flag_member(client: AsyncClient, prefix: str, *, stats: bool, upload: bool) -> tuple[str, str]:
    """现建组(创建即置位 stats/upload 两 flag,usage 恒 False)+ 组员 → (gid, uid)
    (镜像 test_upload_stats_perms.py:105 三 flag 形态的子集)。"""
    r = await client.post("/api/v1/admin/directory/groups", json={
        "name": _uniq(f"{prefix}_grp"), "description": "文件数量统计测试组",
        "can_view_stats": stats, "can_view_usage_stats": False,
        "can_view_upload_stats": upload,
    }, headers=_h(EVAN_ID))
    assert r.status_code == 201, r.text
    gid = r.json()["id"]
    uid = await _create_user(client, f"{prefix}_u")
    rm = await client.post(f"/api/v1/admin/directory/groups/{gid}/members",
                           json={"user_id": uid}, headers=_h(EVAN_ID))
    assert rm.status_code == 201, rm.text
    return gid, uid


async def _delete_group(client: AsyncClient, gid: str) -> None:
    r = await client.delete(f"/api/v1/admin/directory/groups/{gid}", headers=_h(EVAN_ID))
    assert r.status_code == 200, r.text


async def _create_project(
    client: AsyncClient, *, name: str | None = None, grants: list[dict] | None = None,
) -> dict:
    """EVAN 现建 private 项目(可带 initial_grants,镜像 perms 文件:128-137)。"""
    body: dict = {"code": _project_code(), "name": name or _uniq("库存统计项目"),
                  "minio_bucket": "ms-dev", "admin_user_id": EVAN_ID}
    if grants:
        body["initial_grants"] = grants
    r = await client.post("/api/v1/projects", json=body, headers=_h(EVAN_ID))
    assert r.status_code == 201, r.text
    return r.json()


async def _create_folder(
    client: AsyncClient, project_id: str, name: str, *, is_sensitive: bool = False,
) -> dict:
    r = await client.post("/api/v1/folders", json={
        "project_id": project_id, "name": name, "is_sensitive": is_sensitive,
    }, headers=_h(EVAN_ID))
    assert r.status_code == 201, r.text
    return r.json()


async def _insert_asset(
    folder_id: str, filename: str, *, content_type: str | None = None,
    created_at: datetime | None = None, deleted_at: datetime | None = None,
) -> uuid.UUID:
    """DB 直插 asset 行(镜像 test_upload_stats.py:126-146);无窗下 created_at 任意日期均计,minio_key 拼 uuid 保唯一。"""
    from app.db.session import get_sessionmaker
    from app.db.tables import Asset

    async with get_sessionmaker()() as db:
        row = Asset(
            id=uuid.uuid4(), folder_id=uuid.UUID(folder_id), filename=filename,
            minio_bucket="ms-dev", minio_key=f"zz-astat/{uuid.uuid4().hex}/{filename}",
            size_bytes=11, content_type=content_type,
            uploader_id=uuid.UUID(EVAN_ID),
            created_at=created_at, deleted_at=deleted_at, tags={},
        )
        db.add(row)
        await db.commit()
        return row.id


async def _set_project_db(pid: str, **values) -> None:
    """projects 表直改(visibility / is_archived 均无 API 入参;先例 test_default_template.py / perms 文件:167)。"""
    from sqlalchemy import update

    from app.db.session import get_sessionmaker
    from app.db.tables import Project

    async with get_sessionmaker()() as db:
        await db.execute(
            update(Project).where(Project.id == uuid.UUID(pid)).values(**values)
        )
        await db.commit()


async def _grant_folder(client: AsyncClient, fid: str, uid: str) -> None:
    """folder 级 explicit grant(仅一级夹;store.fga.yaml folder#explicit_viewer)。"""
    r = await client.post(f"/api/v1/folders/{fid}/grants",
                          json={"user_id": uid, "level": "viewer"}, headers=_h(EVAN_ID))
    assert r.status_code == 204, r.text


async def _cleanup(client: AsyncClient, *, aids=(), folder_ids=(), project_ids=()) -> None:
    """收尾:purge 资产 → 删夹 → 项目软删(容错不 assert,不掩盖用例内断言)。"""
    for aid in aids:
        await client.delete(f"/api/v1/assets/{aid}", headers=_h(EVAN_ID))
        await client.delete(f"/api/v1/assets/{aid}", params={"hard": "true"},
                            headers=_h(EVAN_ID))
    for fid in folder_ids:
        await client.delete(f"/api/v1/folders/{fid}", headers=_h(EVAN_ID))
    for pid in project_ids:
        await client.delete(f"/api/v1/projects/{pid}", headers=_h(EVAN_ID))


# ─── §7.1 当前库存:无时间窗,老资产计入 + 宇宙零填充 + summary ────────────────
async def test_current_inventory_includes_old_assets(client: AsyncClient) -> None:
    """§7.1 核心区分断言:created_at=2020 年的「很老」资产计入总数(窗口版必漏,此处不传时间参数);
    admin 不传 project_ids → 全部活性项目宇宙零填充,零资产项目行仍在(全 0),summary 同现且 ≥ 本项目 total。"""
    proj = await _create_project(client)
    folder = await _create_folder(client, proj["id"], _uniq("inv_f"))
    a_old = await _insert_asset(folder["id"], "ancient.png", content_type="image/png",
                                created_at=_dt(D_OLD, 12))  # 2020 年老资产
    a_mid = await _insert_asset(folder["id"], "mid.png", content_type="image/png",
                                created_at=_dt(D_IN, 12))
    empty = await _create_project(client)  # 零资产活性项目 → 宇宙零填充行
    try:
        r = await client.get(URL, params=_q(), headers=_h(EVAN_ID))
        assert r.status_code == 200, r.text
        body = r.json()
        row = _row(body, proj["id"])
        assert row is not None and row["total"] == 2, row  # 老资产+新资产都计
        assert row["life_images"] == 2, row
        row_e = _row(body, empty["id"])
        assert row_e is not None, "活性零资产项目必须零填充现形"
        assert row_e["total"] == 0, row_e
        assert set(body["summary"]) == {"life_images", "voice_videos", "life_videos",
                                        "others", "total"}, set(body["summary"])
        assert body["summary"]["total"] >= row["total"], body["summary"]
    finally:
        await _cleanup(client, aids=[a_old, a_mid], folder_ids=[folder["id"]],
                       project_ids=[proj["id"], empty["id"]])


# ─── §7.2 软删资产不计;归档/软删项目不进 rows(即便其下有资产)────────────────
async def test_soft_delete_and_project_liveness_excluded(client: AsyncClient) -> None:
    """§7.2:deleted_at 非空资产不计(预置软删行);归档(DB 直改 is_archived,现无归档 API)与
    软删项目(DELETE /projects)的资产 admin 也不计、行不出现(无窗不影响活性口径,镜像 test_upload_stats.py:312 同款场景)。"""
    proj = await _create_project(client)
    folder = await _create_folder(client, proj["id"], _uniq("live_f"))
    a_live = await _insert_asset(folder["id"], "live.png", content_type="image/png",
                                 created_at=_dt(D_IN, 12))
    a_pre = await _insert_asset(folder["id"], "presoft.png", content_type="image/png",
                                created_at=_dt(D_IN, 12, 1),
                                deleted_at=datetime.now(CN_TZ))
    p_arch = await _create_project(client)
    f_arch = await _create_folder(client, p_arch["id"], _uniq("arch_f"))
    a_arch = await _insert_asset(f_arch["id"], "arch.png", content_type="image/png",
                                 created_at=_dt(D_IN, 12))
    p_del = await _create_project(client)
    f_del = await _create_folder(client, p_del["id"], _uniq("del_f"))
    a_del = await _insert_asset(f_del["id"], "del.png", content_type="image/png",
                                created_at=_dt(D_IN, 12))
    await _set_project_db(p_arch["id"], is_archived=True)
    rd = await client.delete(f"/api/v1/projects/{p_del['id']}", headers=_h(EVAN_ID))
    assert rd.status_code == 200, rd.text
    try:
        r = await client.get(URL, params=_q(), headers=_h(EVAN_ID))
        assert r.status_code == 200, r.text
        body = r.json()
        row = _row(body, proj["id"])
        assert row is not None and row["life_images"] == 1 and row["total"] == 1, row
        assert _row(body, p_arch["id"]) is None, "归档项目行必须不出现"
        assert _row(body, p_del["id"]) is None, "软删项目行必须不出现"
    finally:
        await _cleanup(client, aids=[a_live, a_pre, a_arch, a_del],
                       folder_ids=[folder["id"], f_arch["id"], f_del["id"]],
                       project_ids=[proj["id"], p_arch["id"]])  # p_del 已软删


# ─── §7.3 project_ids 过滤 / 静默丢弃 / 422 边界 ─────────────────────────────
async def test_project_ids_filter_silent_drop_and_422_bounds(client: AsyncClient) -> None:
    """§7.3:指定 id 只统计所选(未选项目即便有资产,行也不出现);未知 id 混入
    静默丢弃不 403;非法 UUID 422(混入合法串亦 422);201 个 422;恰 200 放行
    (未知 id 交集空 → rows==[]);空串视同缺省 = 全部(200)。"""
    p1 = await _create_project(client)
    f1 = await _create_folder(client, p1["id"], _uniq("flt_f1"))
    a1 = await _insert_asset(f1["id"], "f1.png", content_type="image/png",
                             created_at=_dt(D_OLD, 12))  # 2020 年资产,无窗仍计
    p2 = await _create_project(client)
    f2 = await _create_folder(client, p2["id"], _uniq("flt_f2"))
    a2 = await _insert_asset(f2["id"], "f2.png", content_type="image/png",
                             created_at=_dt(D_IN, 12))
    try:
        # 单选 p1:仅 p1 行;p2 有资产但未选 → 行不出现
        r = await client.get(URL, params=_q(pids=[p1["id"]]), headers=_h(EVAN_ID))
        assert r.status_code == 200, r.text
        body = r.json()
        assert [x["project_id"] for x in body["rows"]] == [str(p1["id"])], body["rows"]
        assert _row(body, p1["id"]) is not None and _row(body, p1["id"])["total"] == 1, body
        # 混入未知 id:静默丢弃,结果与单选一致(不 403)
        r2 = await client.get(URL, params=_q(pids=[p1["id"], str(uuid.uuid4())]),
                              headers=_h(EVAN_ID))
        assert r2.status_code == 200, r2.text
        assert [x["project_id"] for x in r2.json()["rows"]] == [str(p1["id"])], r2.json()
        # 多选 p1+p2:两行均现
        r3 = await client.get(URL, params=_q(pids=[p1["id"], p2["id"]]), headers=_h(EVAN_ID))
        assert r3.status_code == 200, r3.text
        got = {x["project_id"] for x in r3.json()["rows"]}
        assert got == {str(p1["id"]), str(p2["id"])}, r3.json()
        # 422 一族:非法 UUID / 混入非法 UUID / 201>200
        bad = [
            (_q(pids="not-a-uuid"), "非法 UUID"),
            (_q(pids=f"{uuid.uuid4()},garbage"), "混入非法 UUID 亦 422"),
            (_q(pids=[str(uuid.uuid4()) for _ in range(201)]), "201>200 个"),
        ]
        for p, why in bad:
            rb = await client.get(URL, params=p, headers=_h(EVAN_ID))
            assert rb.status_code == 422, f"{why} 应 422: {rb.status_code} {rb.text}"
        # 边界正例:恰 200 个(未知 id 静默丢弃,交集空 → rows==[];放行不 422)
        ids200 = [str(uuid.uuid4()) for _ in range(200)]
        r200 = await client.get(URL, params=_q(pids=ids200), headers=_h(EVAN_ID))
        assert r200.status_code == 200, r200.text
        assert r200.json()["rows"] == [], r200.json()
        # 空串 = 缺省全部(单参数契约:strip 后为空 → None,200)
        r_empty = await client.get(URL, params={"project_ids": ""}, headers=_h(EVAN_ID))
        assert r_empty.status_code == 200, r_empty.text
        assert isinstance(r_empty.json()["rows"], list), r_empty.json()
    finally:
        await _cleanup(client, aids=[a1, a2], folder_ids=[f1["id"], f2["id"]],
                       project_ids=[p1["id"], p2["id"]])


# ─── §7.4 非 admin:folder 级 grant 补充行 + 不可见 id 静默丢弃 ────────────────
async def test_folder_grant_supplement_row_and_silent_drop(client: AsyncClient) -> None:
    """§7.4(死角修正,镜像 test_upload_stats_perms.py:342):仅 folder 级 explicit grant、项目
    不可达 → 计数面含其资产,行「有数即现」(补充行,不零填充);显式传入该 id 合法(200 计数,
    不 403);完全不可见 id 显式传入静默丢弃(rows==[],不 403 防探测)。"""
    gid, uid = await _flag_member(client, "asupp", stats=True, upload=True)
    px = await _create_project(client)  # 项目不可达,仅 folder 级 grant
    ph = await _create_project(client)  # 完全不可见(静默丢弃对照)
    fx = await _create_folder(client, px["id"], _uniq("supp_f"))
    a1 = await _insert_asset(fx["id"], "old.jpg", content_type="image/png",
                             created_at=_dt(D_OLD, 12))  # 2020 年资产,无窗必计
    await _grant_folder(client, fx["id"], uid)
    try:
        # 缺省:补充项目行「有数即现」;零可达项目行不出现
        r = await client.get(URL, params=_q(), headers=_h(uid))
        assert r.status_code == 200, r.text
        body = r.json()
        rx = _row(body, px["id"])
        assert rx is not None and rx["life_images"] == 1, rx
        assert _row(body, ph["id"]) is None, "零可达项目行不得出现"
        # 显式传入补充项目 id:合法计数(两层并集 ∩ 所选),rows 恰一行
        r2 = await client.get(URL, params=_q(pids=[px["id"]]), headers=_h(uid))
        assert r2.status_code == 200, r2.text  # 不 403:folder 可达口径合法
        assert [x["project_id"] for x in r2.json()["rows"]] == [str(px["id"])], r2.json()
        # 不可见/未知 id 静默丢弃(§7.3 成员视角):200 不 403,全部丢弃 → rows==[]
        r4 = await client.get(URL, params=_q(pids=[ph["id"], str(uuid.uuid4())]),
                              headers=_h(uid))
        assert r4.status_code == 200, r4.text
        assert r4.json()["rows"] == [], r4.json()
    finally:
        await _cleanup(client, aids=[a1], folder_ids=[fx["id"]],
                       project_ids=[px["id"], ph["id"]])
        await _delete_group(client, gid)


# ─── §7.4 public 项目非敏感夹计入;未受邀 sensitive 零泄露(admin 正控对照)─────
async def test_public_counted_and_sensitive_zero_leak(client: AsyncClient) -> None:
    """§7.4(镜像 test_upload_stats_perms.py:258/314,无窗变体):成员视角 —— public
    项目非敏感 folder 计入(public 直通分支同加项目活性);可见项目内**未受邀**
    sensitive folder 资产不计(零泄露),普通夹照计;admin 正控两夹都计(排除夹具假绿)。"""
    gid, uid = await _flag_member(client, "apub", stats=True, upload=True)
    pp = await _create_project(client)
    await _set_project_db(pp["id"], visibility="public")  # 无 API 入参,DB 直改
    fp = await _create_folder(client, pp["id"], _uniq("pub_f"))
    a_pub = await _insert_asset(fp["id"], "pub.jpg", content_type="image/png",
                                created_at=_dt(D_IN, 12))
    pv = await _create_project(client, grants=[
        {"kind": "user", "id": uid, "roles": ["viewer"]},
    ])
    fn = await _create_folder(client, pv["id"], _uniq("sens_n"))
    sf = await _create_folder(client, pv["id"], _uniq("sens_s"), is_sensitive=True)
    a_norm = await _insert_asset(fn["id"], "norm.png", content_type="image/png",
                                 created_at=_dt(D_IN, 12, 1))
    a_sec = await _insert_asset(sf["id"], "sec.mp4", content_type="video/mp4",
                                created_at=_dt(D_IN, 12, 2))
    try:
        r = await client.get(URL, params=_q(pids=[pp["id"], pv["id"]]), headers=_h(uid))
        assert r.status_code == 200, r.text
        row_p = _row(r.json(), pp["id"])
        assert row_p is not None and row_p["life_images"] == 1, row_p  # public 计入
        row_v = _row(r.json(), pv["id"])
        # 普通夹计入,未受邀 sensitive 夹不计 → 恰 1 图 0 视频(零泄露)
        assert row_v is not None and row_v["life_images"] == 1 and row_v["life_videos"] == 0, row_v
        assert row_v["total"] == 1, row_v
        # admin 正控:两夹都计(证明资产确实在库、夹具无假绿)
        ra = await client.get(URL, params=_q(pids=[pv["id"]]), headers=_h(EVAN_ID))
        row_a = _row(ra.json(), pv["id"])
        assert row_a is not None and row_a["total"] == 2 and row_a["life_videos"] == 1, row_a
    finally:
        await _cleanup(client, aids=[a_pub, a_norm, a_sec],
                       folder_ids=[fp["id"], fn["id"], sf["id"]],
                       project_ids=[pp["id"], pv["id"]])
        await _delete_group(client, gid)


# ─── §7.5 权限矩阵(合取守门,收敛自 test_upload_stats_perms.py:215)──────────
async def test_permission_matrix_conjunction_gate(client: AsyncClient) -> None:
    """require_upload_stats_viewer 合取口径:无 flag(普通用户)403 / 仅父
    stats_viewer 403 / 仅子 upload_stats_viewer 403(合取防「子开父关」不一致
    tuple 绕面板直打接口)/ 父∧子 200 / org admin(系统 admin)直通 200 /
    未认证 401。"""
    for label, stats, upload in [
        ("无 flag", False, False),
        ("仅父 stats_viewer", True, False),
        ("仅子无父 upload_stats_viewer", False, True),
    ]:
        gid, uid = await _flag_member(client, "apmtx", stats=stats, upload=upload)
        r = await client.get(URL, params=_q(), headers=_h(uid))
        assert r.status_code == 403, f"{label} 应 403: {r.status_code} {r.text}"
        await _delete_group(client, gid)
    # 父∧子(upload):200(本端点非 admin 正例)
    gid, uid = await _flag_member(client, "apmtx", stats=True, upload=True)
    ok = await client.get(URL, params=_q(), headers=_h(uid))
    assert ok.status_code == 200, ok.text
    await _delete_group(client, gid)
    # org admin(系统 admin)直通;未认证 401
    r_admin = await client.get(URL, params=_q(), headers=_h(EVAN_ID))
    assert r_admin.status_code == 200, r_admin.text
    r_anon = await client.get(URL, params=_q())
    assert r_anon.status_code == 401, r_anon.text


# ─── §7.6 分类口径表驱动(无窗口下 CASE 不变,D3 单点复用)─────────────────────
async def test_classification_matrix_table_driven(client: AsyncClient) -> None:
    """§7.6:livp→生活图文(即便 video/* mime,CASE 置顶);口播目录视频→口播视频(filename 或所在
    目录路径含「口播视频」,按当前位置匹配);普通 .mp4→生活视频;.png→生活图文;.txt→其他。
    样本独立插入同项目(无时间窗,任意 created_at),逐桶计数与期望一致;total == 样本数 count(桶互斥恒等式同窗口版)。"""
    proj = await _create_project(client)
    folder = await _create_folder(client, proj["id"], _uniq("cls_f"))
    voice_folder = await _create_folder(client, proj["id"], _uniq("口播视频_f"))
    cases = [  # (filename, content_type, 期望桶, 建在口播夹?)
        ("memo.livp", None, "life_images", False),  # livp 置顶(空 mime)
        ("memo2.livp", "video/mp4", "life_images", False),  # livp > video mime
        ("口播视频_开场.mp4", "video/mp4", "voice_videos", False),  # filename 命中
        ("take3.mp4", "video/mp4", "voice_videos", True),  # 所在目录前缀命中
        ("a.mp4", "video/mp4", "life_videos", False),  # 普通 mp4
        ("pic.png", "image/png", "life_images", False),  # png
        ("note.txt", "text/plain", "others", False),  # txt
    ]
    expect: dict[str, int] = {}
    aids: list[uuid.UUID] = []
    try:
        for i, (fname, ctype, bucket, in_voice) in enumerate(cases):
            fid = voice_folder["id"] if in_voice else folder["id"]
            aids.append(await _insert_asset(fid, fname, content_type=ctype,
                                            created_at=_dt(D_IN, 12, i)))
            expect[bucket] = expect.get(bucket, 0) + 1
        r = await client.get(URL, params=_q(pids=[proj["id"]]), headers=_h(EVAN_ID))
        assert r.status_code == 200, r.text
        row = _row(r.json(), proj["id"])
        assert row is not None, r.json()
        got = {k: row[k] for k in ("life_images", "voice_videos", "life_videos", "others")}
        assert got == expect, (got, expect)
        assert row["total"] == sum(expect.values()) == len(cases), row
    finally:
        await _cleanup(client, aids=aids, folder_ids=[folder["id"], voice_folder["id"]],
                       project_ids=[proj["id"]])


# ─── §7.7/§7.8 恒等式 + 排序:total=四桶和;summary=逐列和;total desc→名 asc ───
async def test_identity_summary_and_sorting(client: AsyncClient) -> None:
    """§7.7:响应逐行断言 total == 四桶之和(恒等式);summary == rows 五列逐列和(后端为准)。
    §7.8:排序 total desc → project_name asc(并列按名字典序,ASCII 名避免 CJK collation 歧义,
    先例同 test_upload_stats_perms.py:399);夹具 created_at 全落 2020 年 —— 无窗仍计,顺带复核 §7.1 区分点。"""
    spec = [  # (项目名, [(filename, content_type)])
        ("as-b", [("b1.png", "image/png"), ("b2.mp4", "video/mp4"),
                  ("b3.zip", "application/zip")]),
        ("as-a", [("a1.png", "image/png"), ("a2.png", "image/png"),
                  ("a3.mp4", "video/mp4")]),
        ("as-c", []),  # 零计数项目 → 零填充行,排序垫底
    ]
    made: tuple[list, list, list] = ([], [], [])  # aids, folder_ids, project_ids
    try:
        for pname, assets in spec:
            proj = await _create_project(client, name=pname)
            if assets:
                folder = await _create_folder(client, proj["id"], _uniq("idt_f"))
                for i, (fname, ctype) in enumerate(assets):
                    made[0].append(await _insert_asset(folder["id"], fname, content_type=ctype,
                                                       created_at=_dt(D_OLD, 12, i)))
                made[1].append(folder["id"])
            made[2].append(proj["id"])
        r = await client.get(URL, params=_q(pids=list(made[2])), headers=_h(EVAN_ID))
        assert r.status_code == 200, r.text
        body = r.json()
        rows = body["rows"]
        assert len(rows) == 3, rows  # 单选交集:恰三行
        # 恒等式(§7.7):逐行 total == 四桶之和
        for x in rows:
            four = x["life_images"] + x["voice_videos"] + x["life_videos"] + x["others"]
            assert x["total"] == four, x
        # 排序(§7.8):total desc(3,3,0)→ 并列按 project_name asc(as-a < as-b)
        assert [(x["project_name"], x["total"]) for x in rows] == [
            ("as-a", 3), ("as-b", 3), ("as-c", 0),
        ], rows
        # summary == rows 五列逐列和;抽对:四桶期望 3/0/2/1,total 6
        cols = ("life_images", "voice_videos", "life_videos", "others", "total")
        for col in cols:
            assert body["summary"][col] == sum(x[col] for x in rows), (col, body["summary"], rows)
        assert body["summary"] == {"life_images": 3, "voice_videos": 0, "life_videos": 2,
                                   "others": 1, "total": 6}, body["summary"]
    finally:
        await _cleanup(client, aids=made[0], folder_ids=made[1], project_ids=made[2])
