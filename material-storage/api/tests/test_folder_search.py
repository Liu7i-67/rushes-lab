"""全局文件夹搜索 GET /api/v1/folders/search — 单测 + 容器 e2e(2026-12-10 PC 方案 §5.2 / §7 Step 2)。

离线部分(本机可跑,不依赖容器):直调 endpoint(search_folders)+ StubDB /
StubPermissions 替身,沿用 test_download_attachment.py 的「直调 endpoint + stub
依赖」惯例(不连真 DB / OpenFGA):
  - q 空串 400;LIKE 通配(% _ \\)转义进 SQL 绑定参数(ESCAPE '\\');
  - 正常命中 path_names / path_ids 正序链(一级夹 → 自身);
  - 孤儿守门:非 admin 回溯链上出现未授权敏感祖先 → 丢弃(admin 对照保留);
  - limit / offset 透传;direct_file_count 回填(缺 GROUP BY 行默认 0);
  - SQL 结构钉死(防漂移):Project.deleted_at IS NULL / ILIKE ESCAPE /
    ORDER BY updated_at DESC, id DESC / CTE depth<64 止环 / Python seen 防环;
  - 空 q 与零可达集合早退不跑主 SQL。
容器部分(需 env + PG + OpenFGA,容器内跑;离线自动 skip,写法照 test_search_labels.py):
  - /search 未被 /{folder_id} UUID 路由遮蔽(否则 422,方案 §6 表格 3-1);
  - 鉴权 401;空 q 400。
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.elements import TextClause

from app.routers.assets import _escape_like
from app.routers.folders import search_folders


# ─── 离线替身(stub 依赖,同 test_download_attachment.py 惯例)─────────────────
class StubResult:
    """execute() 返回值替身:scalars().all() 与 .all() 两形态都兜住。"""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> StubResult:
        return self

    def all(self) -> list[Any]:
        return self._rows


class StubDB:
    """按语句形态分发的最小 db 替身:CTE(TextClause)/ 主查询(LIKE)/
    计数(count())/ public 并集(Folder.id)四类;记录关键语句供结构断言。"""

    def __init__(
        self,
        *,
        public_folder_ids: list[uuid.UUID] | None = None,
        hit_rows: list[Any] | None = None,
        anc_rows: list[Any] | None = None,
        count_rows: list[Any] | None = None,
    ) -> None:
        self.public_folder_ids = list(public_folder_ids or [])
        self.hit_rows = list(hit_rows or [])
        self.anc_rows = list(anc_rows or [])
        self.count_rows = list(count_rows or [])
        self.calls: list[tuple[str, str]] = []  # (kind, sql)
        self.main_sql: str | None = None
        self.main_params: dict[str, Any] | None = None
        self.cte_sql: str | None = None
        self.cte_params: dict[str, Any] | None = None

    async def execute(self, stmt: Any, params: Any = None) -> StubResult:
        if isinstance(stmt, TextClause):
            self.calls.append(("cte", stmt.text))
            self.cte_sql = stmt.text
            self.cte_params = dict(params or {})
            return StubResult(self.anc_rows)
        sql = str(stmt)
        if "LIKE" in sql.upper():
            # 结构断言按 PG 方言渲染(生产 asyncpg 走 ILIKE + ESCAPE;默认方言
            # 渲染 lower() LIKE,断言取 PG 口径与 assets.search 同款)
            compiled = stmt.compile(dialect=postgresql.dialect())
            self.calls.append(("main", str(compiled)))
            self.main_sql = str(compiled)
            self.main_params = dict(compiled.params)
            return StubResult(self.hit_rows)
        if "count(" in sql.lower():
            self.calls.append(("count", sql))
            return StubResult(self.count_rows)
        self.calls.append(("public", sql))
        return StubResult(self.public_folder_ids)


class StubPermissions:
    """list_objects 替身:按 object_type 返回预置授权集合。"""

    def __init__(self, granted: dict[str, list[str]] | None = None) -> None:
        self.granted = granted or {}
        self.list_calls: list[tuple[str, str]] = []

    async def list_objects(self, user_subject: str, relation: str, object_type: str) -> list[str]:
        self.list_calls.append((object_type, relation))
        return list(self.granted.get(object_type, []))


# ─── 工厂 ─────────────────────────────────────────────────────────────────────
def mk_user() -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), subject="user:u1")


def mk_project(name: str) -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), name=name, visibility="private", deleted_at=None)


def mk_folder(
    name: str,
    *,
    project: SimpleNamespace | None = None,
    parent: SimpleNamespace | None = None,
    sensitive: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id if project else uuid.uuid4(),
        parent_folder_id=parent.id if parent else None,
        name=name,
        minio_prefix=f"{name}/",
        is_sensitive=sensitive,
        created_at=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
        updated_at=datetime(2026, 12, 10, 10, 0, tzinfo=UTC),
    )


async def _call(
    db: StubDB,
    permissions: StubPermissions,
    user: SimpleNamespace,
    *,
    is_system_admin: bool = False,
    q: str = "精修",
    limit: int = 50,
    offset: int = 0,
) -> list[Any]:
    return await search_folders(
        q=q, db=db, permissions=permissions, user=user,  # type: ignore[arg-type]
        is_system_admin=is_system_admin, limit=limit, offset=offset,
    )


# ─── ① 入参校验 ───────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_empty_q_400() -> None:
    """strip 后空串 400(含纯空白);文案与 assets/search 同款。"""
    for bad in ("", "   ", "\t \n"):
        with pytest.raises(HTTPException) as ei:
            await _call(StubDB(), StubPermissions(), mk_user(), q=bad)
        assert ei.value.status_code == 400
        assert "q 不能为空" in str(ei.value.detail)


@pytest.mark.asyncio
async def test_like_wildcards_escaped() -> None:
    """% _ \\ 通配符按字面匹配:_escape_like 先翻倍反斜杠再转义 % _,进绑定参数。"""
    q = "100%_完\\成"
    db = StubDB(hit_rows=[])
    await _call(db, StubPermissions(), mk_user(), q=q, is_system_admin=True)
    assert db.main_params is not None
    expected = f"%{_escape_like(q)}%"
    assert expected in db.main_params.values()          # 转义后的 pattern 进绑定参数
    assert "\\%" in expected and "\\_" in expected      # % 与 _ 各自转义
    assert "\\\\" in expected                           # 反斜杠翻倍
    assert db.main_sql is not None
    assert "ESCAPE" in db.main_sql.upper()              # ESCAPE '\\' 进 SQL


# ─── ② 正常命中:路径正序链 + 字段回填 ────────────────────────────────────────
@pytest.mark.asyncio
async def test_hit_path_chain_in_order() -> None:
    """命中深层夹:path_names / path_ids 为一级夹 → 自身的正序链,CTE 入参命中集。"""
    proj = mk_project("婚礼项目")
    root = mk_folder("2026拍摄", project=proj)
    child = mk_folder("精修", parent=root, project=proj)
    grand = mk_folder("精修成片", parent=child, project=proj)
    db = StubDB(
        hit_rows=[(grand, proj.name)],
        anc_rows=[
            (grand.id, child.id, "精修成片", False),
            (child.id, root.id, "精修", False),
            (root.id, None, "2026拍摄", False),
        ],
        count_rows=[(grand.id, 7)],
    )
    out = await _call(db, StubPermissions(), mk_user(), is_system_admin=True, q="成片")
    assert [o.id for o in out] == [grand.id]
    o = out[0]
    assert o.path_names == ["2026拍摄", "精修", "精修成片"]
    assert o.path_ids == [root.id, child.id, grand.id]
    assert o.project_id == proj.id and o.project_name == proj.name
    assert o.parent_folder_id == child.id and o.name == "精修成片"
    assert o.is_sensitive is False and o.direct_file_count == 7
    assert o.created_at == grand.created_at and o.updated_at == grand.updated_at
    assert db.cte_params is not None and db.cte_params["matched_ids"] == [grand.id]


@pytest.mark.asyncio
async def test_page_order_preserved_and_limit_offset_passed() -> None:
    """页内序(SQL 已排)原样保留;LIMIT/OFFSET 进主查询(截断由 SQL 侧执行,
    stub 只回放页内行,不模拟 SQL 分页)。"""
    proj = mk_project("p")
    f1 = mk_folder("精修1", project=proj)
    f2 = mk_folder("精修2", project=proj)
    f3 = mk_folder("精修3", project=proj)
    db = StubDB(
        hit_rows=[(f1, "p"), (f2, "p"), (f3, "p")],  # updated_at DESC, id DESC 页内序
        anc_rows=[(f.id, None, f.name, False) for f in (f1, f2, f3)],
    )
    out = await _call(db, StubPermissions(), mk_user(), is_system_admin=True, limit=2, offset=5)
    assert [o.id for o in out] == [f1.id, f2.id, f3.id]  # 页内序原样保留
    assert db.main_sql is not None
    assert "LIMIT" in db.main_sql and "OFFSET" in db.main_sql
    assert db.main_params is not None
    assert {2, 5} <= set(db.main_params.values())  # limit=2 / offset=5 透传


@pytest.mark.asyncio
async def test_no_hits_skips_cte_and_count() -> None:
    """零命中:只跑主查询,CTE 与计数不发起。"""
    db = StubDB(hit_rows=[])
    out = await _call(db, StubPermissions(), mk_user(), is_system_admin=True, q="不存在")
    assert out == []
    assert [k for k, _ in db.calls] == ["main"]


# ─── ③ 孤儿守门(历史「敏感夹下嵌套普通子夹」FGA 断链)─────────────────────────
@pytest.mark.asyncio
async def test_orphan_gate_drops_unauthorized_sensitive_ancestor() -> None:
    """public 项目敏感夹下的普通子夹(SQL 可查)但祖先链含未授权敏感夹:
    非 admin 剔除该条;admin 对照全保留。"""
    proj = mk_project("public项目")
    s = mk_folder("机密目录", project=proj, sensitive=True)
    orphan = mk_folder("孤儿普通夹", parent=s, project=proj)
    normal = mk_folder("正常夹", project=proj)
    hits = [(orphan, proj.name), (normal, proj.name)]
    anc = [
        (orphan.id, s.id, "孤儿普通夹", False),
        (s.id, None, "机密目录", True),
        (normal.id, None, "正常夹", False),
    ]
    # outsider:零 FGA 授权,public 并集给出 orphan + normal
    db = StubDB(public_folder_ids=[orphan.id, normal.id], hit_rows=hits, anc_rows=anc)
    out = await _call(db, StubPermissions(granted={}), mk_user(), q="夹")
    assert [o.id for o in out] == [normal.id]
    # 对照:系统 admin 直通不过守门
    db2 = StubDB(hit_rows=hits, anc_rows=anc)
    out2 = await _call(db2, StubPermissions(), mk_user(), is_system_admin=True, q="夹")
    assert [o.id for o in out2] == [orphan.id, normal.id]


@pytest.mark.asyncio
async def test_orphan_gate_allows_authorized_sensitive_ancestor() -> None:
    """已授权敏感夹(list_objects sensitive_folder 可达)不算孤儿:保留且路径含敏感祖先。"""
    proj = mk_project("p")
    s = mk_folder("机密目录", project=proj, sensitive=True)
    child = mk_folder("授权可见子夹", parent=s, project=proj)
    perms = StubPermissions(granted={"sensitive_folder": [str(s.id)]})
    db = StubDB(
        hit_rows=[(child, proj.name)],
        anc_rows=[(child.id, s.id, "授权可见子夹", False), (s.id, None, "机密目录", True)],
    )
    out = await _call(db, perms, mk_user(), q="子夹")
    assert [o.id for o in out] == [child.id]
    assert out[0].path_names == ["机密目录", "授权可见子夹"]
    assert out[0].is_sensitive is False


@pytest.mark.asyncio
async def test_non_admin_lists_both_object_types_and_early_return() -> None:
    """非 admin 必须取 folder + sensitive_folder 双型 list_objects;可达集合为空
    (无授权且无 public 并集)早退 [],主查询不跑(方案 §5.2 第 5 条第 2 步)。"""
    db = StubDB(public_folder_ids=[])
    perms = StubPermissions(granted={})
    out = await _call(db, perms, mk_user(), is_system_admin=False, q="x")
    assert out == []
    assert {k for k, _ in perms.list_calls} == {"folder", "sensitive_folder"}
    assert [k for k, _ in db.calls] == ["public"]


@pytest.mark.asyncio
async def test_admin_never_touches_permissions() -> None:
    """系统 admin 直通:不调 list_objects、不跑 public 并集查询。"""
    proj = mk_project("p")
    f = mk_folder("精修", project=proj)
    db = StubDB(hit_rows=[(f, "p")], anc_rows=[(f.id, None, "精修", False)])
    perms = StubPermissions()
    out = await _call(db, perms, mk_user(), is_system_admin=True)
    assert [o.id for o in out] == [f.id]
    assert perms.list_calls == []
    assert [k for k, _ in db.calls] == ["main", "cte", "count"]


# ─── ④ direct_file_count ──────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_direct_file_count_group_by_and_default_zero() -> None:
    """计数走 GROUP BY 直出(活跃口径,stub 已按 deleted_at IS NULL 过滤);缺行默认 0。"""
    proj = mk_project("p")
    f1 = mk_folder("有文件", project=proj)
    f2 = mk_folder("无文件", project=proj)
    db = StubDB(
        hit_rows=[(f1, "p"), (f2, "p")],
        anc_rows=[(f1.id, None, "有文件", False), (f2.id, None, "无文件", False)],
        count_rows=[(f1.id, 4)],
    )
    out = await _call(db, StubPermissions(), mk_user(), is_system_admin=True)
    assert {o.name: o.direct_file_count for o in out} == {"有文件": 4, "无文件": 0}


# ─── ⑤ 防环(结构性脏数据兜底)───────────────────────────────────────────────
@pytest.mark.asyncio
async def test_seen_set_breaks_ancestor_cycle() -> None:
    """伪造祖先环(a.parent=b 且 b.parent=a):Python seen 集合截断,不无限回溯挂死
    (DB CTE depth<64 之外的二次防线,方案 §5.2 第 5 条第 4 步)。"""
    proj = mk_project("p")
    a = mk_folder("A夹", project=proj)
    b = mk_folder("B夹", parent=a, project=proj)
    db = StubDB(
        hit_rows=[(b, "p")],
        anc_rows=[(b.id, a.id, "B夹", False), (a.id, b.id, "A夹", False)],
    )
    out = await _call(db, StubPermissions(), mk_user(), is_system_admin=True, q="B")
    assert [o.id for o in out] == [b.id]
    assert len(out[0].path_ids) == 2  # b → a 后遇环截断


# ─── ⑥ SQL 结构防漂移(迁移/重排回归闸,照 test_db_schema 风格)───────────────
@pytest.mark.asyncio
async def test_sql_guards_pinned() -> None:
    """主查询必须钉死:Project.deleted_at 过滤(方案 §6 表格 4-2)+ ILIKE ESCAPE +
    稳定排序 updated_at DESC, id DESC;CTE 必须 WITH RECURSIVE + depth<64 止环;
    非 admin 的 public 并集查询同样带 deleted_at。"""
    proj = mk_project("p")
    f = mk_folder("精修", project=proj)
    db = StubDB(hit_rows=[(f, "p")], anc_rows=[(f.id, None, "精修", False)])
    await _call(db, StubPermissions(), mk_user(), is_system_admin=True)
    sql = db.main_sql or ""
    assert "deleted_at IS NULL" in sql
    assert "ILIKE" in sql and "ESCAPE" in sql
    assert "updated_at DESC" in sql and "id DESC" in sql
    assert db.cte_sql is not None
    assert "WITH RECURSIVE" in db.cte_sql
    assert "depth < 64" in db.cte_sql
    # 非 admin:public 并集查询也必须滤已删除项目
    db2 = StubDB(public_folder_ids=[])
    await _call(db2, StubPermissions(granted={}), mk_user(), is_system_admin=False)
    pub_sql = next(s for k, s in db2.calls if k == "public")
    assert "deleted_at IS NULL" in pub_sql
    assert "visibility" in pub_sql and "is_sensitive" in pub_sql


# ═══ 容器 e2e(需 env + PG + OpenFGA + seed;离线自动 skip)═════════════════════
EVAN_ID = "3f1b659e-9ef1-4e65-aa03-4407ad7bcfc4"


def _h(user_id: str) -> dict[str, str]:
    return {"X-User-Id": user_id}


@pytest.fixture(scope="session")
async def client():
    """ASGI 客户端(env=dev X-User-Id 模拟身份;离线无 env/PG → skip)。"""
    try:
        from app.main import create_app

        app = create_app()
    except Exception as e:  # 离线环境:无 env 配置 → 容器用例整体跳过
        pytest.skip(f"离线环境无 app 配置,跳过容器 e2e: {e}")
        return
    try:
        async with app.router.lifespan_context(app):  # type: ignore[attr-defined]
            from httpx import ASGITransport, AsyncClient

            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                yield ac
    except Exception as e:  # lifespan 失败(容器内缺 PG/OpenFGA)→ skip
        pytest.skip(f"容器环境不可用(需 PG/OpenFGA): {e}")


@pytest.mark.asyncio
async def test_e2e_search_route_not_shadowed_by_uuid_param(client) -> None:
    """路由顺序回归:/search 声明在 /{folder_id} 之前 —— 若被遮蔽此处 422
    (方案 §6 表格 3-1 硬闸)。"""
    r = await client.get("/api/v1/folders/search", params={"q": "现场"}, headers=_h(EVAN_ID))
    assert r.status_code == 200, r.text
    assert isinstance(r.json(), list)


@pytest.mark.asyncio
async def test_e2e_search_requires_auth(client) -> None:
    r = await client.get("/api/v1/folders/search", params={"q": "x"})
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_e2e_search_empty_q_400(client) -> None:
    r = await client.get("/api/v1/folders/search", params={"q": "   "}, headers=_h(EVAN_ID))
    assert r.status_code == 400, r.text
