"""成员认领 + 管理员修改创建人 — 后端集成测试(T1-T12+补强 T13)。

跑在 ms-api 容器里(`docker exec ms-api pytest`)。唯一需求依据:
docs/qdev/2026-12-07-member-claim-and-audit-search.md §4.1 接口契约/判定规则
+ §6.1 测试方案 T1-T12 + §7 决策 D1-D7。(认领端点由并行任务开发中,本文件按
文档契约编写,冲突以需求文档为准 —— 同 test_directory_users_ext.py 先例。)

harness/夹具照抄 test_user_delegation.py(组 finally 删,用户靠唯一 marker 不清理;
**cookie 纪律**:共享 client 永远只带 X-User-Id)。白名单创建人构造:
claimable_creator_usernames 默认 "evan",按 lower(username) 精确匹配 —— seed
Evan(username="evan")建号即满足 created_by ∈ 白名单,统一以 EVAN 建号构造
「白名单创建人」目标;API 建号重名预检是 lower 匹配(409),再造 Evan 大小写
变体必 409,大小写兼容不在 API 集成射程(见任务汇报)。预期前置(同
test_user_delegation.py):seed_demo_data.py 已跑过(Evan = 真 user + org admin;
outsider = fake 零权限);OpenFGA store/model 已 push;env=dev(X-User-Id header
模拟身份);迁移 20261115_0021 已 upgrade。
"""
from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.db.session import get_sessionmaker
from app.main import create_app

# seed 写死的真 user / fake outsider / 422 错误标识(同 test_user_delegation.py 惯例)
EVAN_ID = "3f1b659e-9ef1-4e65-aa03-4407ad7bcfc4"
OUTSIDER_ID = "00000000-0000-0000-0000-0000000000aa"
_INVALID_CREATED_BY = "invalid_created_by"  # §4.1.5 创建人不存在的 422 marker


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


# 测试内现建辅助(组/用户一律现建;原始响应 helper 状态码由调用方断言)
async def _create_group(client: AsyncClient, prefix: str = "mc_grp") -> dict:
    r = await client.post("/api/v1/admin/directory/groups", json={
        "name": _uniq(prefix), "description": "member claim 测试组",
    }, headers=_h(EVAN_ID))
    assert r.status_code == 201, r.text
    return r.json()


async def _post_user(client: AsyncClient, actor: str, username: str, name: str,
                     group_ids: list[str] | None = None):
    """POST /admin/directory/users 原始响应(actor 可为 admin/组长,不断言状态码)。"""
    body: dict = {"username": username, "name": name}
    if group_ids is not None:
        body["group_ids"] = group_ids
    return await client.post("/api/v1/admin/directory/users", json=body, headers=_h(actor))


async def _create_user(client: AsyncClient, prefix: str = "mc_usr", *,
                       name: str | None = None, email: str | None = None,
                       group_ids: list[str] | None = None) -> dict:
    """EVAN 建号 → UserCreateOut dict(created_by=EVAN 天然命中认领白名单);email 按需直传。"""
    body: dict = {"username": _uniq(prefix), "name": name or f"MC {prefix}"}
    if email is not None:
        body["email"] = email
    if group_ids is not None:
        body["group_ids"] = group_ids
    r = await client.post("/api/v1/admin/directory/users", json=body, headers=_h(EVAN_ID))
    assert r.status_code == 201, r.text
    return r.json()


async def _add_group_member(client: AsyncClient, gid: str, uid: str) -> None:
    r = await client.post(f"/api/v1/admin/directory/groups/{gid}/members",
                          json={"user_id": uid}, headers=_h(EVAN_ID))
    assert r.status_code == 201, r.text


async def _delete_group(client: AsyncClient, gid: str) -> None:
    """删组;已删(404)视为成功(finally 幂等兜底,file_deleter 收尾惯例)。"""
    r = await client.delete(f"/api/v1/admin/directory/groups/{gid}", headers=_h(EVAN_ID))
    assert r.status_code in (200, 404), r.text


async def _cleanup_groups(client: AsyncClient, *gids: str) -> None:
    for gid in gids:
        await _delete_group(client, gid)


async def _make_delegator(client: AsyncClient, prefix: str = "mc",
                          target_ids: list[str] | None = None) -> tuple[str, str, str]:
    """标准授权组合(照 test_user_delegation.py):建组+组长+入组+PATCH 授权 → (gid, uid, name)。"""
    g = await _create_group(client, f"{prefix}_mgr")
    r = await _post_user(client, EVAN_ID, _uniq(f"{prefix}_boss"), f"{prefix} 授权组长")
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    await _add_group_member(client, g["id"], uid)
    if target_ids is not None:
        rp = await client.patch(f"/api/v1/admin/directory/groups/{g['id']}",
                                json={"user_create_group_ids": list(target_ids)},
                                headers=_h(EVAN_ID))
        assert rp.status_code == 200, rp.text
    return g["id"], uid, f"{prefix} 授权组长"


async def _get_user_detail(client: AsyncClient, uid: str) -> dict:
    """admin 视角用户详情(断言归属/原子性用;created_by 出参为本次契约)。"""
    r = await client.get(f"/api/v1/admin/directory/users/{uid}", headers=_h(EVAN_ID))
    assert r.status_code == 200, r.text
    return r.json()


async def _list_users(client: AsyncClient, actor: str, **params: object) -> dict:
    """GET /users → {items,total,limit,offset}(EVAN 全量,组长按 created_by 过滤)。"""
    r = await client.get("/api/v1/admin/directory/users",
                         params=params or None, headers=_h(actor))
    assert r.status_code == 200, r.text
    return r.json()


async def _search_claimable(client: AsyncClient, actor: str, q: str, **params: object):
    """GET /users/claimable 原始响应(422/403 场景不断言 200)。"""
    return await client.get("/api/v1/admin/directory/users/claimable",
                            params={"q": q, **params}, headers=_h(actor))


async def _claim_raw(client: AsyncClient, actor: str, uid: str):
    """POST /users/{uid}/claim 原始响应(403/409 场景不断言 200)。"""
    return await client.post(f"/api/v1/admin/directory/users/{uid}/claim",
                             headers=_h(actor))


async def _audit_events(client: AsyncClient, event_type: str, actor_user_id: str) -> list[dict]:
    """按 event_type + actor 拉 audit 原始条目(audit 接口 admin-only,固定用 EVAN 读)。"""
    r = await client.get("/api/v1/admin/audit", params={
        "event_type": event_type, "actor_user_id": actor_user_id, "limit": 500,
    }, headers=_h(EVAN_ID))
    assert r.status_code == 200, r.text
    return list(r.json())


async def _db_created_by(user_id: str) -> str | None:
    """users.created_by 直查(T9 落库断言;读库照 test_user_delegation._grant_row_count)。"""
    async with get_sessionmaker()() as db:
        res = await db.execute(
            text("SELECT created_by FROM users WHERE id = :v"), {"v": user_id})
        row = res.first()
        return None if row is None or row[0] is None else str(row[0])


def _hit(body: dict, uid: str) -> dict | None:
    """claimable 搜索结果按 id 精确命中本测试造的目标(q 模糊圈定防串扰)。"""
    return next((i for i in body["items"] if i["id"] == uid), None)


@pytest.mark.asyncio
async def test_claim_t01_ungranted_search_and_claim_403(client: AsyncClient) -> None:
    """T1:无用户模块权限普通用户(admin 建但无组)与 fake outsider 对
    GET /users/claimable 与 POST /users/{id}/claim 均 403(守门先于存在性)。"""
    y = await _create_user(client, "mc_t1_target", name="T1 admin建目标")
    plain = await _create_user(client, "mc_t1_plain", name="T1 无组用户")
    for boss in (plain["id"], OUTSIDER_ID):
        assert (await _search_claimable(client, boss, "mc_t1")).status_code == 403, boss
        assert (await _claim_raw(client, boss, y["id"])).status_code == 403, boss


@pytest.mark.asyncio
async def test_claim_t02_non_admin_patch_created_by_403(client: AsyncClient) -> None:
    """T2(§4.1.5/F7):非 admin PATCH 自建用户携带 created_by(哪怕同值)→ 403,
    杜绝绕过前端探测;目标 created_by 不变。"""
    t1 = await _create_group(client, "mc_t2_tgt")
    gid, uid, _ = await _make_delegator(client, "mc_t2", [t1["id"]])
    try:
        r0 = await _post_user(client, uid, _uniq("mc_t2_new"), "T2 自建目标")
        assert r0.status_code == 201, r0.text
        x = r0.json()
        url = f"/api/v1/admin/directory/users/{x['id']}"
        # 同值(created_by == 当前创建人自己)与异值都直接拒
        assert (await client.patch(url, json={"created_by": uid}, headers=_h(uid))
                ).status_code == 403
        assert (await client.patch(url, json={"created_by": EVAN_ID}, headers=_h(uid))
                ).status_code == 403
        det = await _get_user_detail(client, x["id"])
        assert det["created_by"] == uid, det  # 两次 403 均未落库
    finally:
        await _cleanup_groups(client, gid, t1["id"])


@pytest.mark.asyncio
async def test_claim_t03_search_422_and_fuzzy_matching(client: AsyncClient) -> None:
    """T3(§4.1.4/F2):缺 q / 空串 / 纯空格 → 422;按登录名片段、姓名片段模糊
    命中;email 不参与匹配;条目含契约字段。"""
    t1 = await _create_group(client, "mc_t3_tgt")
    gid, uid, _ = await _make_delegator(client, "mc_t3", [t1["id"]])
    mk_u, mk_n, mk_e = (uuid.uuid4().hex[:8] for _ in range(3))
    try:
        member = await _create_user(
            client, f"mcu{mk_u}", name=f"T3 姓名{mk_n}号", email=f"z{mk_e}@example.com",
            group_ids=[t1["id"]])
        # 参数校验:缺 q / 空串 / 纯空格 → 422(空格经 strip 判空,文案见 §4.1.4)
        r0 = await client.get("/api/v1/admin/directory/users/claimable", headers=_h(uid))
        assert r0.status_code == 422, r0.text
        assert (await _search_claimable(client, uid, "")).status_code == 422
        r2 = await _search_claimable(client, uid, "   ")
        assert r2.status_code == 422 and "登录名或姓名" in r2.text, r2.text
        # 登录名片段命中 + 条目契约字段 + 组名回显
        ru = await _search_claimable(client, uid, mk_u, limit=50)
        assert ru.status_code == 200, ru.text
        bu = ru.json()
        assert set(bu.keys()) >= {"items", "total"}, bu
        hit = _hit(bu, member["id"])
        assert hit is not None, bu
        assert set(hit.keys()) >= {"id", "username", "name", "is_active",
                                   "group_names", "claim_status", "created_by_name"}, hit
        assert t1["name"] in hit["group_names"], hit
        rn_ = await _search_claimable(client, uid, mk_n, limit=50)  # 姓名片段命中
        assert rn_.status_code == 200 and _hit(rn_.json(), member["id"]), rn_.text
        # email 片段不参与匹配(仅 username/name,§4.1.4)
        re_ = await _search_claimable(client, uid, mk_e, limit=50)
        assert re_.status_code == 200 and _hit(re_.json(), member["id"]) is None, re_.text
    finally:
        await _cleanup_groups(client, gid, t1["id"])


@pytest.mark.asyncio
async def test_claim_t04_unauthorized_group_ineligible_and_claim_403(
    client: AsyncClient,
) -> None:
    """T4(F3/D7):目标含任一非授权组 → 搜索行 ineligible 且 created_by_name=null,
    直调 claim → 403;附带 D1:无任何组的目标同款 ineligible(空集不可认领)。"""
    t1 = await _create_group(client, "mc_t4_tgt")
    other = await _create_group(client, "mc_t4_other")   # 真实存在但未授权
    gid, uid, _ = await _make_delegator(client, "mc_t4", [t1["id"]])
    try:
        mixed = await _create_user(client, "mc_t4_mix", name="T4 越权组目标",
                                   group_ids=[t1["id"], other["id"]])
        loner = await _create_user(client, "mc_t4_lone", name="T4 无组目标")
        r = await _search_claimable(client, uid, "mc_t4_", limit=50)
        assert r.status_code == 200, r.text
        hm, hl = _hit(r.json(), mixed["id"]), _hit(r.json(), loner["id"])
        assert hm is not None and hl is not None, r.text
        for hit in (hm, hl):
            assert hit["claim_status"] == "ineligible", hit
            assert hit["created_by_name"] is None, hit  # D7:规则 1 不回显创建人
        assert (await _claim_raw(client, uid, mixed["id"])).status_code == 403
    finally:
        await _cleanup_groups(client, gid, other["id"], t1["id"])


@pytest.mark.asyncio
async def test_claim_t05_rule1_priority_hides_creator(client: AsyncClient) -> None:
    """T5(F3/D7):目标既含非授权组、创建人又已被组长1认领 → 规则 1 优先仍
    ineligible,不泄露组长1 创建人姓名;直调 claim → 403(非 409)。"""
    t1 = await _create_group(client, "mc_t5_tgt")
    other = await _create_group(client, "mc_t5_other")
    gid1, uid1, name1 = await _make_delegator(client, "mc_t5a", [t1["id"]])
    gid2, uid2, _ = await _make_delegator(client, "mc_t5b", [t1["id"]])
    try:
        # 组长1 建号(created_by=组长1,非白名单;建号组只能 ⊆ 授权域),admin 补入越权组
        # other → 目标同时命中规则 1(含非授权组)与规则 2(创建人非白名单)
        r0 = await _post_user(client, uid1, _uniq("mc_t5_mix"), "T5 双重命中目标",
                              [t1["id"]])
        assert r0.status_code == 201, r0.text
        x = r0.json()
        await _add_group_member(client, other["id"], x["id"])
        r = await _search_claimable(client, uid2, x["username"], limit=50)
        assert r.status_code == 200, r.text
        hit = _hit(r.json(), x["id"])
        assert hit is not None, r.text
        assert hit["claim_status"] == "ineligible", hit
        assert hit["created_by_name"] is None and name1 not in r.text, hit  # 不泄露归属
        assert (await _claim_raw(client, uid2, x["id"])).status_code == 403  # 非 409
    finally:
        await _cleanup_groups(client, gid1, gid2, other["id"], t1["id"])


@pytest.mark.asyncio
async def test_claim_t06_admin_and_self_ineligible_and_claim_403(
    client: AsyncClient,
) -> None:
    """T6(§2.2 陷阱 1/D1):目标为系统管理员账号(即使无组,seed Evan 即是)或
    操作者本人 → ineligible;直调 claim 均 403。"""
    t1 = await _create_group(client, "mc_t6_tgt")
    gid, uid, boss_name = await _make_delegator(client, "mc_t6", [t1["id"]])
    try:
        r = await _search_claimable(client, uid, "evan", limit=50)
        assert r.status_code == 200, r.text
        hit = _hit(r.json(), EVAN_ID)   # 按 id 精确命中 seed Evan 行(防大小写/他人串扰)
        assert hit is not None, r.text
        assert hit["claim_status"] == "ineligible", hit
        assert (await _claim_raw(client, uid, EVAN_ID)).status_code == 403
        # 本人:组长(created_by=EVAN 白名单、在授权组内)无本人规则将判 claimable;
        # 按姓名片段命中自己(helper 只回传 name 不回传 username)
        rs = await _search_claimable(client, uid, boss_name, limit=50)
        assert rs.status_code == 200, rs.text
        hit_self = _hit(rs.json(), uid)
        assert hit_self is not None and hit_self["claim_status"] == "ineligible", rs.text
        assert (await _claim_raw(client, uid, uid)).status_code == 403
    finally:
        await _cleanup_groups(client, gid, t1["id"])


@pytest.mark.asyncio
async def test_claim_t07_non_whitelist_creator_already_claimed_409(
    client: AsyncClient,
) -> None:
    """T7(F4):目标在授权组内但创建人非白名单(组长自建)→ already_claimed 且
    created_by_name 正确;直调 claim → 409(文案含当前创建人姓名)。"""
    t1 = await _create_group(client, "mc_t7_tgt")
    gid, uid, name = await _make_delegator(client, "mc_t7", [t1["id"]])
    try:
        r0 = await _post_user(client, uid, _uniq("mc_t7_new"), "T7 组长自建目标",
                              [t1["id"]])
        assert r0.status_code == 201, r0.text
        x = r0.json()
        r = await _search_claimable(client, uid, x["username"], limit=50)
        assert r.status_code == 200, r.text
        hit = _hit(r.json(), x["id"])
        assert hit is not None, r.text
        assert hit["claim_status"] == "already_claimed", hit
        assert hit["created_by_name"] == name, hit
        rc = await _claim_raw(client, uid, x["id"])
        assert rc.status_code == 409 and name in rc.text, rc.text
    finally:
        await _cleanup_groups(client, gid, t1["id"])


@pytest.mark.asyncio
async def test_claim_t08_claimable_claim_success_then_manage(client: AsyncClient) -> None:
    """T8(F5):目标在授权组内且创建人为白名单(seed Evan)→ claimable;claim
    → 200 且 created_by 变组长;随后组长 GET /users 可见并可 disable/enable/PATCH。"""
    t1 = await _create_group(client, "mc_t8_tgt")
    gid, uid, name = await _make_delegator(client, "mc_t8", [t1["id"]])
    try:
        member = await _create_user(client, "mc_t8_new", name="T8 待认领目标",
                                    group_ids=[t1["id"]])   # created_by=EVAN(白名单)
        r = await _search_claimable(client, uid, member["username"], limit=50)
        assert r.status_code == 200, r.text
        hit = _hit(r.json(), member["id"])
        assert hit is not None and hit["claim_status"] == "claimable", r.text
        # 执行认领 → 200,created_by 变当前组长(响应含新 created_by/created_by_name)
        rc = await _claim_raw(client, uid, member["id"])
        assert rc.status_code == 200, rc.text
        out = rc.json()
        assert out["created_by"] == uid and out["created_by_name"] == name, out
        # 组长主列表可见(F5:主列表自动出现该成员)
        body = await _list_users(client, uid, q=member["username"])
        assert body["total"] == 1 and body["items"][0]["id"] == member["id"], body
        # 可管理:disable → enable → PATCH 全 200(§13 放宽口径,归属已认领)
        url = f"/api/v1/admin/directory/users/{member['id']}"
        rd = await client.post(f"{url}/disable", headers=_h(uid))
        assert rd.status_code == 200, rd.text
        det = await _get_user_detail(client, member["id"])
        assert det["is_active"] is False and det["created_by"] == uid, det
        re_ = await client.post(f"{url}/enable", headers=_h(uid))
        assert re_.status_code == 200, re_.text
        rp = await client.patch(url, json={"name": "T8 认领后改名"}, headers=_h(uid))
        assert rp.status_code == 200 and rp.json()["name"] == "T8 认领后改名", rp.text
    finally:
        await _cleanup_groups(client, gid, t1["id"])


@pytest.mark.asyncio
async def test_claim_t09_two_leads_second_conflict_409(client: AsyncClient) -> None:
    """T9(F6/§2.2 陷阱 5):两名组长先后认领同一成员 → 第一人 200、第二人 409
    (文案含第一人姓名);库内 created_by = 第一人;搜索刷新为 already_claimed。"""
    t1 = await _create_group(client, "mc_t9_tgt")
    gid1, uid1, name1 = await _make_delegator(client, "mc_t9a", [t1["id"]])
    gid2, uid2, _ = await _make_delegator(client, "mc_t9b", [t1["id"]])
    try:
        member = await _create_user(client, "mc_t9_new", name="T9 争抢目标",
                                    group_ids=[t1["id"]])
        assert (await _claim_raw(client, uid1, member["id"])).status_code == 200
        r2 = await _claim_raw(client, uid2, member["id"])
        assert r2.status_code == 409 and name1 in r2.text, r2.text
        assert await _db_created_by(member["id"]) == uid1  # 库内归属 = 第一人
        rs = await _search_claimable(client, uid2, member["username"], limit=50)
        assert rs.status_code == 200, rs.text
        hit = _hit(rs.json(), member["id"])
        assert hit is not None and hit["claim_status"] == "already_claimed", rs.text
        assert hit["created_by_name"] == name1, hit
    finally:
        await _cleanup_groups(client, gid1, gid2, t1["id"])


@pytest.mark.asyncio
async def test_claim_t10_user_claimed_audit_full_details(client: AsyncClient) -> None:
    """T10(F8/§4.1.6):认领成功后 user_claimed 审计 details 七键完整且值正确;
    resolved_names 含 user_id/old_created_by/new_created_by(白名单补名)。"""
    t1 = await _create_group(client, "mc_t10_tgt")
    gid, uid, name = await _make_delegator(client, "mc_t10", [t1["id"]])
    try:
        member = await _create_user(client, "mc_t10_new", name="T10 审计目标",
                                    group_ids=[t1["id"]])
        assert (await _claim_raw(client, uid, member["id"])).status_code == 200
        evs = [e for e in await _audit_events(client, "user_claimed", uid)
               if (e.get("details") or {}).get("user_id") == member["id"]]
        assert evs, "应查到 user_claimed 审计记录"
        d = evs[0]["details"]
        assert set(d.keys()) >= {"user_id", "username", "name", "old_created_by",
                                 "old_created_by_name", "new_created_by",
                                 "new_created_by_name"}, d
        assert d["username"] == member["username"] and d["name"] == member["name"], d
        assert d["old_created_by"] == EVAN_ID and d["old_created_by_name"] == "Evan", d
        assert d["new_created_by"] == uid and d["new_created_by_name"] == name, d
        rn = evs[0]["resolved_names"]
        assert rn.get("user_id") == member["name"], rn
        assert rn.get("old_created_by") == "Evan" and rn.get("new_created_by") == name, rn
    finally:
        await _cleanup_groups(client, gid, t1["id"])


@pytest.mark.asyncio
async def test_claim_t11_admin_get_and_patch_created_by(client: AsyncClient) -> None:
    """T11(F7/F9/D6):admin 详情回显 created_by+created_by_name;PATCH 改创建人
    成功(旧创建人列表失位、新创建人列表出现);未改创建人的 PATCH 不产生冗余 diff;
    user_updated 审计 changes.created_by 含 old/new/old_name/new_name。"""
    t1 = await _create_group(client, "mc_t11_tgt")
    gid1, uid1, name1 = await _make_delegator(client, "mc_t11a", [t1["id"]])
    gid2, uid2, name2 = await _make_delegator(client, "mc_t11b", [t1["id"]])
    try:
        r0 = await _post_user(client, uid1, _uniq("mc_t11_new"), "T11 归属流转目标",
                              [t1["id"]])
        assert r0.status_code == 201, r0.text
        x = r0.json()
        det = await _get_user_detail(client, x["id"])
        assert det["created_by"] == uid1 and det["created_by_name"] == name1, det
        body0 = await _list_users(client, uid1, q=x["username"])
        assert body0["total"] == 1, body0  # 基线:原创建人可见
        # 未改创建人的 PATCH(name-only)→ 不产生 created_by 冗余 diff(F9)
        rn_ = await client.patch(f"/api/v1/admin/directory/users/{x['id']}",
                                 json={"name": "T11 仅改名"}, headers=_h(EVAN_ID))
        assert rn_.status_code == 200, rn_.text
        # 改创建人 → 200,响应回显新归属
        rp = await client.patch(f"/api/v1/admin/directory/users/{x['id']}",
                                json={"created_by": uid2}, headers=_h(EVAN_ID))
        assert rp.status_code == 200, rp.text
        out = rp.json()
        assert out["created_by"] == uid2 and out["created_by_name"] == name2, out
        # 列表易主:旧创建人不再可见、新创建人出现
        old_view = await _list_users(client, uid1, q=x["username"])
        assert old_view["total"] == 0, old_view
        new_view = await _list_users(client, uid2, q=x["username"])
        assert new_view["total"] == 1 and new_view["items"][0]["id"] == x["id"], new_view
        assert new_view["items"][0]["created_by_name"] == name2, new_view
        # 审计:两条 user_updated —— name-only 无 created_by 冗余 diff(F9),
        # 改归属那条含 old/new/old_name/new_name 四值(D6)
        evs = [e for e in await _audit_events(client, "user_updated", EVAN_ID)
               if (e.get("details") or {}).get("user_id") == x["id"]]
        assert evs, "应查到 user_updated 审计记录"
        nodes = [(e.get("details") or {}).get("changes") or {} for e in evs]
        assert any("created_by" not in n for n in nodes), nodes  # name-only 无冗余 diff
        cd = [n["created_by"] for n in nodes if n.get("created_by")]
        assert cd, nodes
        cd = cd[0]
        assert cd["old"] == uid1 and cd["new"] == uid2, cd
        assert cd["old_name"] == name1 and cd["new_name"] == name2, cd
    finally:
        await _cleanup_groups(client, gid1, gid2, t1["id"])


@pytest.mark.asyncio
async def test_claim_t12_invalid_created_by_422_atomic(client: AsyncClient) -> None:
    """T12(F7/D5):admin PATCH created_by 传不存在 UUID / 目标本人 / null /
    已停用用户 → 全部 422 且不落库(每次失败后详情归属不变,原子)。"""
    member = await _create_user(client, "mc_t12_new", name="T12 原子性目标")
    disabled = await _create_user(client, "mc_t12_off", name="T12 已停用用户")
    rd = await client.post(f"/api/v1/admin/directory/users/{disabled['id']}/disable",
                           headers=_h(EVAN_ID))
    assert rd.status_code == 200, rd.text
    url = f"/api/v1/admin/directory/users/{member['id']}"
    cases = [
        ("不存在", {"created_by": str(uuid.uuid4())}, _INVALID_CREATED_BY),
        ("本人", {"created_by": member["id"]}, None),
        ("null", {"created_by": None}, None),
        ("已停用", {"created_by": disabled["id"]}, None),
    ]
    for label, body, marker in cases:
        r = await client.patch(url, json=body, headers=_h(EVAN_ID))
        assert r.status_code == 422, (label, r.text)
        if marker:
            assert marker in r.text, (label, r.text)
        det = await _get_user_detail(client, member["id"])
        assert det["created_by"] == EVAN_ID, (label, det)  # 原子:归属未被改动


@pytest.mark.asyncio
async def test_claim_t13_admin_operator_bypasses_group_checks(client: AsyncClient) -> None:
    """T13 补强(§2.2 陷阱 3/§4.1.3/D4):admin 的 allowed_group_ids=空集=「不限制」,
    判定须对 is_system_admin 短路组校验、直达创建人层,不可拿空集做子集校验。
    目标=无任何组的 Evan 自建普通成员 —— 同款目标对普通组长判 ineligible(no_group,
    D1,见 T4);admin 搜索必 already_claimed(创建人=操作者本人,幂等口径)、直调
    claim 409(非组越权 403,文案含当前创建人);admin PATCH created_by 换成普通
    用户(T11 已证可行)后仍 already_claimed/409 且回显新创建人(D4:规则 2 对
    admin 依旧生效,白名单外创建人不可 200 认领)—— ineligible/403 与
    already_claimed/409 之差钉死「空集短路 + admin 不走组校验」。对照组(无授权
    用户搜索/认领 403)T1 已覆盖,不重复。"""
    target = await _create_user(client, "mc_t13_new", name="T13 无组目标")
    x = await _create_user(client, "mc_t13_x", name="T13 换挂创建人")  # 非白名单创建人
    # ① 搜索:无组目标对组长=ineligible;admin 短路组校验落到创建人层
    r = await _search_claimable(client, EVAN_ID, target["username"], limit=50)
    assert r.status_code == 200, r.text
    hit = _hit(r.json(), target["id"])
    assert hit is not None, r.text
    assert hit["claim_status"] != "ineligible", hit  # 陷阱 3:空集未参与组校验
    assert hit["claim_status"] == "already_claimed", hit
    assert hit["created_by_name"] == "Evan", hit  # already_claimed 回显创建人(D7)
    # ② 直调 claim:409(幂等)=走到了创建人层;若误拿空集做组校验 → 403「你无法认领该成员」
    rc = await _claim_raw(client, EVAN_ID, target["id"])
    assert rc.status_code == 409 and "Evan" in rc.text, rc.text
    # ③ admin PATCH created_by→普通用户后:仍 already_claimed/409,规则 2 对 admin 生效
    url = f"/api/v1/admin/directory/users/{target['id']}"
    rp = await client.patch(url, json={"created_by": x["id"]}, headers=_h(EVAN_ID))
    assert rp.status_code == 200, rp.text
    r2 = await _search_claimable(client, EVAN_ID, target["username"], limit=50)
    hit2 = _hit(r2.json(), target["id"])
    assert r2.status_code == 200 and hit2 is not None, r2.text
    assert hit2["claim_status"] == "already_claimed", hit2
    assert hit2["created_by_name"] == x["name"], hit2
    rc2 = await _claim_raw(client, EVAN_ID, target["id"])
    assert rc2.status_code == 409 and x["name"] in rc2.text, rc2.text
    assert await _db_created_by(target["id"]) == x["id"]  # 两次 409 均未改归属
