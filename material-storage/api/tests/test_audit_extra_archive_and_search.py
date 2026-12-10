"""独立审计补充用例(2026-12-10 pc-project-explorer 测试子智能体;只新增不改存量)。

覆盖三个既有测试未覆盖的行为:
  1. §5.2 文件夹搜索 —— 「命中夹本身是敏感夹」三分支之一:非 admin 经
     list_objects(sensitive_folder#can_view) 授权的敏感夹自身被命中 → 保留
     (守门只针对祖先链,chain[0] 排除自身)。
  2. §5.3 _expand_archive_targets 全流程集成(既有端点测试是「单夹扁平世界」,
     树形展开/嵌套根剔除/敏感孤儿分支截断/显式资产落根/空目录权限门控只被
     纯函数单测覆盖,拼装层无用例):
     - 多层真实树 + sanitize 同级撞名 (1) 去重 + 空夹目录条目;
     - 选集含未授权敏感根 → 整根不展开;敏感夹分支截断 → 其后代不展开;
     - 显式 asset_ids 落 ZIP 根;partial denied 时 entries 排除 denied 并审计;
     - 全 denied → 403;树在夹无文件 → 400;单夹文件名规则。
  3. worker generate_archive_download_zip —— job 时间预算耗尽(deadline 先于
     条目循环触发)→ _BatchZipFailure 收尾 + 失败标记 + 零上传。

全部离线 stub(照 tests/test_archive_download_link.py / test_folder_search.py 惯例)。
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

import app.workers.batch_download as bd
from app.routers.folders import search_folders
from app.services.archive_download import (
    _expand_archive_targets,
    audit_archive_denied,
)
from app.workers.batch_download import (
    batch_fail_key,
    batch_manifest_key,
    generate_archive_download_zip,
    sanitize_zip_segment,
)


# ═══════════════════════════════════════════════════════════════════════════════
# ─── ① §5.2:命中夹本身是敏感夹(非 admin、已授权)→ 保留 ─────────────────────────
class _SearchResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _SearchResult:
        return self

    def all(self) -> list[Any]:
        return self._rows


class _SearchDB:
    """test_folder_search.StubDB 同形态最小替身(独立定义,不跨测试文件 import)。"""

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

    async def execute(self, stmt: Any, params: Any = None) -> _SearchResult:
        from sqlalchemy.sql.elements import TextClause

        if isinstance(stmt, TextClause):
            return _SearchResult(self.anc_rows)
        sql = str(stmt)
        if "LIKE" in sql.upper():
            return _SearchResult(self.hit_rows)
        if "count(" in sql.lower():
            return _SearchResult(self.count_rows)
        return _SearchResult(self.public_folder_ids)


class _SearchPerms:
    def __init__(self, granted: dict[str, list[str]] | None = None) -> None:
        self.granted = granted or {}

    async def list_objects(self, user_subject: str, relation: str, object_type: str) -> list[str]:
        return list(self.granted.get(object_type, []))


def _sfolder(
    name: str,
    *,
    parent: SimpleNamespace | None = None,
    sensitive: bool = False,
) -> SimpleNamespace:
    pid = uuid.uuid4()
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=pid,
        parent_folder_id=parent.id if parent else None,
        name=name,
        minio_prefix=f"{name}/",
        is_sensitive=sensitive,
        created_at=datetime(2026, 12, 10, tzinfo=UTC),
        updated_at=datetime(2026, 12, 10, tzinfo=UTC),
    )


async def test_sensitive_folder_itself_hit_retained_when_authorized() -> None:
    """非 admin 命中已授权敏感夹自身:守门排除 chain[0](命中夹自身),保留该条,
    路径链只含敏感夹自身;is_sensitive=True 原样回显。"""
    proj_name = "p"
    s = _sfolder("机密夹", sensitive=True)
    s.project_name = proj_name
    perms = _SearchPerms(granted={
        "sensitive_folder": [str(s.id)],
        "folder": [],
    })
    db = _SearchDB(
        # list_objects 返回的敏感夹 id 进可达集合 → 主查询命中
        public_folder_ids=[],
        hit_rows=[(s, proj_name)],
        anc_rows=[(s.id, None, "机密夹", True)],
        count_rows=[(s.id, 3)],
    )
    user = SimpleNamespace(id=uuid.uuid4(), subject="user:u1")
    out = await search_folders(
        q="机密", db=db, permissions=perms, user=user,  # type: ignore[arg-type]
        is_system_admin=False, limit=50, offset=0,
    )
    assert [o.id for o in out] == [s.id], "已授权敏感夹自身命中必须保留"
    assert out[0].is_sensitive is True
    assert out[0].path_names == ["机密夹"]
    assert out[0].path_ids == [s.id]
    assert out[0].direct_file_count == 3


async def test_sensitive_folder_hit_dropped_when_ancestor_unauthorized() -> None:
    """对照分支:命中夹自身是普通夹、父链上敏感夹未授权 → 丢弃(既有用例覆盖
    public 并集路径;此处验证 private 项目 list_objects(folder) 可达同样受守门)。"""
    proj_name = "p"
    s = _sfolder("机密夹", sensitive=True)
    child = _sfolder("普通子夹", parent=s)
    perms = _SearchPerms(granted={"folder": [str(child.id)], "sensitive_folder": []})
    db = _SearchDB(
        public_folder_ids=[],
        hit_rows=[(child, proj_name)],
        anc_rows=[(child.id, s.id, "普通子夹", False), (s.id, None, "机密夹", True)],
    )
    user = SimpleNamespace(id=uuid.uuid4(), subject="user:u1")
    out = await search_folders(
        q="子夹", db=db, permissions=perms, user=user,  # type: ignore[arg-type]
        is_system_admin=False, limit=50, offset=0,
    )
    assert out == [], "祖先敏感夹未授权 → 该条丢弃(孤儿守门与项目可见性来源无关)"


# ═══════════════════════════════════════════════════════════════════════════════
# ─── ② §5.3:_expand_archive_targets 多层树全流程集成 ────────────────────────────
def _mk_settings():
    from app.settings import Settings

    return Settings(
        env="test",
        db_url="postgresql+asyncpg://u:p@localhost/db",
        redis_url="redis://localhost:6379/0",
        minio_endpoint_internal="http://minio:9000",
        minio_endpoint_public="http://localhost:9000",
        minio_access_key="k",
        minio_secret_key="s",
        openfga_api_url="http://openfga:8080",
        openfga_store_id="01TEST",
        web_app_base_url="http://localhost/ms-static/web/",
        session_jwt_secret="test-secret",
    )


def _tree_row(name: str, *, fid: uuid.UUID | None = None, parent: Any = None,
              project_id: uuid.UUID | None = None, sensitive: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        id=fid if fid is not None else uuid.uuid4(),
        parent_folder_id=parent.id if parent is not None else None,
        name=name,
        project_id=project_id,
        is_sensitive=sensitive,
    )


def _asset_row(filename: str, folder: Any, *, size: int = 100) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        deleted_at=None,
        filename=filename,
        folder_id=folder.id,
        minio_bucket="ms-proj",
        minio_key=f"{folder.name}/{filename}",
        size_bytes=size,
        content_type="application/octet-stream",
        tags={},
    )


class TreeDB:
    """忠实替身:按「实体 + 是否 JOIN + 绑定 UUID 参数」分派,过滤语义与真实 SQL
    对齐(比 test_archive_endpoint.ArchiveDB 的整表回放更严格 —— in_() 集合真正生效)。"""

    def __init__(self, *, project: Any, folders: list[Any], assets: list[Any]) -> None:
        from app.db.tables import Asset, Folder, Project

        self._Asset, self._Folder, self._Project = Asset, Folder, Project
        self._project = project
        self._folders = folders
        self._assets = assets

    @staticmethod
    def _compile(stmt: Any) -> Any:
        return stmt.compile(dialect=postgresql.dialect())

    @classmethod
    def _uuid_params(cls, compiled: Any) -> list[uuid.UUID]:
        out: list[uuid.UUID] = []
        raw_vals: list[Any] = []
        for v in compiled.params.values():
            # in_() 的编译参数值是列表,逐项展开
            raw_vals.extend(v if isinstance(v, (list, tuple, set)) else [v])
        for v in raw_vals:
            try:
                out.append(uuid.UUID(str(v)))
            except (ValueError, TypeError, AttributeError):
                continue
        return out

    @staticmethod
    def _has_join(compiled_sql: str) -> bool:
        return "join" in compiled_sql.lower()

    async def get(self, model: Any, pk: Any) -> Any | None:
        if model is self._Project:
            return self._project
        return None

    async def execute(self, stmt: Any, *a: Any, **kw: Any) -> Any:
        entity = stmt.column_descriptions[0]["entity"]
        compiled = self._compile(stmt)
        ids = self._uuid_params(compiled)
        joined = self._has_join(str(compiled))
        if entity is self._Folder:
            if joined:
                rows = [f for f in self._folders if f.id in set(ids)]
            else:
                rows = [f for f in self._folders
                        if not ids or f.project_id in set(ids)]
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))
        if entity is self._Asset:
            if joined:  # 显式所选资产:id in (...)
                rows = [a for a in self._assets if a.id in set(ids)]
            else:       # 展开目录活跃文件:folder_id in (...)
                rows = [a for a in self._assets if a.folder_id in set(ids)]
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))


class TreeWorld:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, private: bool = True) -> None:
        import app.services.archive_download as svc

        self.pid = uuid.uuid4()
        self.project = SimpleNamespace(
            id=self.pid, name="p", deleted_at=None,
            visibility="private" if private else "public",
            minio_bucket="ms-proj",
        )
        # 树:P
        #   A(现场:图) ── A1(原图) ── A2(图:)  A3(图?)  E(空夹)  S(机密,敏感)
        #                                                  └─ D(孤儿)
        #   B(敏感根,敏感) ── B1
        #   N(圈外普通夹,只被显式资产引用)
        self.a = _tree_row("现场:图", project_id=self.pid)
        self.a1 = _tree_row("原图", parent=self.a, project_id=self.pid)
        self.a2 = _tree_row("图:", parent=self.a, project_id=self.pid)
        self.a3 = _tree_row("图?", parent=self.a, project_id=self.pid)
        self.e = _tree_row("空夹", parent=self.a, project_id=self.pid)
        self.s = _tree_row("机密", parent=self.a, project_id=self.pid, sensitive=True)
        self.d = _tree_row("孤儿", parent=self.s, project_id=self.pid)
        self.b = _tree_row("敏感根", project_id=self.pid, sensitive=True)
        self.b1 = _tree_row("敏感根子夹", parent=self.b, project_id=self.pid)
        self.n = _tree_row("圈外夹", project_id=self.pid)
        self.folders = [self.a, self.a1, self.a2, self.a3, self.e,
                        self.s, self.d, self.b, self.b1, self.n]
        self.f1 = _asset_row("f1.jpg", self.a1)
        self.f2 = _asset_row("f2.jpg", self.a3)
        self.f3 = _asset_row("f3.jpg", self.a)
        self.f_d = _asset_row("hidden.jpg", self.d)     # 截断分支内,绝不能入包
        self.f_b = _asset_row("hidden2.jpg", self.b1)   # 未授权敏感根子树内
        self.f_n = _asset_row("e1.jpg", self.n)         # 圈外,只被显式 asset_ids 引用
        self.assets = [self.f1, self.f2, self.f3, self.f_d, self.f_b, self.f_n]
        self.db = TreeDB(project=self.project, folders=self.folders, assets=self.assets)
        self.user = SimpleNamespace(id=uuid.uuid4(), subject="user:u1")
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(svc, "get_settings", lambda: _mk_settings())

    def perms(self, *, deny_download_folders: set[uuid.UUID] | None = None,
              deny_view_sensitive: bool = True) -> PermStub:
        return PermStub(
            deny_download_folders=deny_download_folders or set(),
            deny_view_sensitive=deny_view_sensitive,
        )


class PermStub:
    """FGA 替身:sensitive_folder#can_view 全拒(未授权敏感);folder#can_view 全允
    (private 项目普通根夹可见);can_download 按 deny_download_folders。"""

    def __init__(self, *, deny_download_folders: set[uuid.UUID],
                 deny_view_sensitive: bool) -> None:
        self.deny_download = {str(x) for x in deny_download_folders}
        self.deny_view_sensitive = deny_view_sensitive
        self.calls: list[tuple[str, str, str]] = []

    async def check(self, *, user_subject: str, relation: str, object_type: str,
                    object_id: str, current_time: Any = None) -> bool:
        self.calls.append((relation, object_type, object_id))
        if relation == "can_view" and object_type == "sensitive_folder":
            return not self.deny_view_sensitive
        if relation == "can_download":
            return object_id not in self.deny_download
        return True  # folder#can_view(private 项目普通根夹)

    async def list_objects(self, user_subject: str, relation: str, object_type: str) -> list[str]:
        return []


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.set_nx_keys: list[str] = []

    async def set(self, name: str, value: Any, *, nx: bool = False,
                  ex: int | None = None, **kw: Any) -> Any:
        if nx:
            self.set_nx_keys.append(name)
            if name in self.store:
                return None
        self.store[name] = str(value)
        return True


async def _expand(world: TreeWorld, perms: PermStub, *, folder_ids: Any,
                  asset_ids: Any = (), redis: Any = None, audit: Any = None):
    return await _expand_archive_targets(
        world.db, perms,
        user=world.user, is_system_admin=False,
        folder_ids=list(folder_ids), asset_ids=list(asset_ids),
        redis=redis, audit=audit, audit_ctx={"request_ip": "127.0.0.1"},
    )


async def test_expand_full_tree_layout(monkeypatch: pytest.MonkeyPatch) -> None:
    """多层树:嵌套根剔除 + sanitize 撞名 (1) + 截断分支不入包 + 显式资产落根 +
    空目录门控 + 单夹清洗名 ZIP 文件名。"""
    world = TreeWorld(monkeypatch)
    perms = world.perms()
    ts = await _expand(world, perms, folder_ids=[world.a.id, world.a1.id],
                       asset_ids=[world.f_n.id])
    rel = dict(ts.entries)  # entries 键为 str(asset_id) (manifest/compute_archive_key 契约)
    # 嵌套根 A1 被剔除后仍经 A 展开进包,rel_dir 挂 A 下
    assert rel[str(world.f3.id)] == "现场_图", "根夹清洗『现场:图』→『现场_图』"
    assert rel[str(world.f1.id)] == "现场_图/原图"
    assert rel[str(world.f2.id)] == "现场_图/图_ (1)", "『图:』『图?』清洗撞名同级 (1) 递增"
    assert rel[str(world.f_n.id)] == "", "显式散选资产落 ZIP 根"
    assert str(world.f_d.id) not in rel, "敏感孤儿分支内的文件绝不能入包"
    assert str(world.f_b.id) not in rel, "未授权敏感根子树内的文件绝不能入包"
    assert len(rel) == 4, "入包 = 3 个展开目录文件 + 1 个显式散选,无多无漏"
    assert ts.empty_dirs == ["现场_图/图_", "现场_图/空夹"], (
        "空目录:清洗后空名夹 + 真空夹,均 can_download True;sorted 确定性"
    )
    assert ts.denied_ids == [] and ts.missing_count == 0
    assert ts.bucket == "ms-proj"
    # 单夹文件名:选了 2 夹(嵌套根) → 打包下载多选名,不取根夹名
    assert ts.filename.startswith("打包下载_2个文件夹_1个文件_")
    # 截断分支敏感夹没有任何 can_download check(展开层已截断,零 FGA 放大)
    dl_sens = [c for c in perms.calls if c[0] == "can_download"
               and c[1] == "sensitive_folder"]
    assert dl_sens == [], "截断分支不产生 can_download 检查"


async def test_expand_single_folder_filename(monkeypatch: pytest.MonkeyPatch) -> None:
    world = TreeWorld(monkeypatch)
    perms = world.perms()
    ts = await _expand(world, perms, folder_ids=[world.a.id])
    assert ts.filename.startswith("现场_图_"), "单夹无散选 → 清洗根夹名_{时间戳}.zip"
    assert ts.filename.endswith(".zip")


async def test_expand_partial_denied_excluded_and_audited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """显式资产所在夹 can_download=False 且资产级也无 grant → denied:不入 entries、
    计数进 skipped、逐条 download_denied 审计(SETNX 去重);其余文件正常放行。"""
    world = TreeWorld(monkeypatch)
    perms = world.perms(deny_download_folders={world.n.id, world.f_n.id})
    redis, writes = _FakeRedis(), []

    class _Audit:
        async def write(self, **kw: Any) -> None:
            writes.append(kw)

    ts = await _expand(world, perms, folder_ids=[world.a.id],
                       asset_ids=[world.f_n.id], redis=redis, audit=_Audit())
    rel = dict(ts.entries)
    assert str(world.f_n.id) not in rel, "denied 资产不入包"
    assert ts.denied_ids == [str(world.f_n.id)]
    assert rel[str(world.f3.id)] == "现场_图", "其余文件正常放行"
    assert len(writes) == 1
    assert writes[0]["event_type"] == "download_denied"
    assert writes[0]["target_asset_id"] == world.f_n.id
    assert writes[0]["details"]["kind"] == "archive_zip"
    # 轮询复评(同选集)SETNX 去重,审计不放大
    await audit_archive_denied(
        redis, _Audit(), world.user,
        {"f": [str(world.a.id)], "a": [str(world.f_n.id)]},
        ts.denied_ids, None,
    )
    assert len(writes) == 1


async def test_expand_all_denied_403(monkeypatch: pytest.MonkeyPatch) -> None:
    world = TreeWorld(monkeypatch)
    perms = world.perms(deny_download_folders={
        world.a.id, world.a1.id, world.a3.id, world.n.id, world.e.id, world.a2.id,
        world.f1.id, world.f2.id, world.f3.id, world.f_n.id,  # 降级单资产检查也全拒
    })
    with pytest.raises(HTTPException) as ei:
        await _expand(world, perms, folder_ids=[world.a.id],
                      asset_ids=[world.f_n.id])
    assert ei.value.status_code == 403
    assert "均无下载权限" in str(ei.value.detail)


async def test_expand_empty_folder_selection_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """选的夹存在但夹内(含后代)无任何活跃文件 → 400 不产空包。"""
    world = TreeWorld(monkeypatch)
    world.assets = []  # 全项目无文件
    world.db = TreeDB(project=world.project, folders=world.folders, assets=[])
    perms = world.perms()
    with pytest.raises(HTTPException) as ei:
        await _expand(world, perms, folder_ids=[world.e.id])
    assert ei.value.status_code == 400
    assert "没有可下载的文件" in str(ei.value.detail)


async def test_expand_deleted_project_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """已逻辑删除项目:所选夹行被联表过滤 → 400 所选目标不存在或已删除。"""
    world = TreeWorld(monkeypatch)
    world.project.deleted_at = datetime.now(UTC)
    perms = world.perms()
    with pytest.raises(HTTPException) as ei:
        await _expand(world, perms, folder_ids=[world.a.id])
    assert ei.value.status_code == 400
    assert "不存在或已删除" in str(ei.value.detail)


async def test_expand_missing_selection_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    """不存在的 UUID 计入 missing_count,不炸不误报。"""
    world = TreeWorld(monkeypatch)
    perms = world.perms()
    ghost = uuid.uuid4()
    ts = await _expand(world, perms, folder_ids=[world.a.id, ghost])
    assert ts.missing_count == 1


async def test_expand_admin_bypasses_all_fga(monkeypatch: pytest.MonkeyPatch) -> None:
    """系统 admin:未授权敏感根/孤儿分支全展开,零 FGA 调用。"""
    world = TreeWorld(monkeypatch)
    perms = world.perms()
    ts = await _expand_archive_targets(
        world.db, perms,
        user=world.user, is_system_admin=True,
        folder_ids=[world.a.id, world.b.id], asset_ids=[],
    )
    rel = dict(ts.entries)
    assert rel[str(world.f_d.id)] == "现场_图/机密/孤儿", "admin 直通敏感孤儿分支"
    assert rel[str(world.f_b.id)] == "敏感根/敏感根子夹"
    assert perms.calls == [], "admin 零 OpenFGA 调用"


# ═══════════════════════════════════════════════════════════════════════════════
# ─── ③ worker:时间预算耗尽 ──────────────────────────────────────────────────────
class _WorkerRedis:
    def __init__(self) -> None:
        self.store: dict[str, tuple[str, float]] = {}
        self.eval_args: list[tuple] = []

    def seed(self, name: str, value: str, ttl: int = 600) -> None:
        self.store[name] = (str(value), time.time() + ttl)

    def alive(self, name: str) -> bool:
        item = self.store.get(name)
        return item is not None and item[1] > time.time()

    async def get(self, name: str) -> str | None:
        item = self.store.get(name)
        if item is None or item[1] <= time.time():
            return None
        return item[0]

    async def set(self, name: str, value: Any, *, ex: int | None = None,
                  nx: bool = False, **kw: Any) -> Any:
        if nx and self.alive(name):
            return None
        self.store[name] = (str(value), time.time() + (ex or 0))
        return True

    async def eval(self, script: Any, numkeys: int = 0, *keys_and_args: Any, **kw: Any) -> int:
        self.eval_args.append(keys_and_args)
        strs = [a for a in keys_and_args if isinstance(a, str)]
        names = [a for a in strs if a.startswith("batchzip:")]
        rest = [a for a in strs if not a.startswith("batchzip:")]
        nums = [int(a) for a in keys_and_args
                if isinstance(a, int) and not isinstance(a, bool)]
        token = rest[-1] if rest else ""
        ttl = nums[0] if nums else None
        if len(names) == 2:
            if ttl:  # 续期:两键值都含 token 才生效
                g, a = self.store.get(names[0]), self.store.get(names[1])
                if g is None or a is None or token not in g[0] or token not in a[0]:
                    return 0
                stamp = time.time() + ttl
                self.store[names[0]] = (g[0], stamp)
                self.store[names[1]] = (a[0], stamp)
                return 1
            deleted = 0  # 释放:值匹配才删
            for n in names:
                cur = self.store.get(n)
                if cur is not None and token in cur[0]:
                    self.store.pop(n, None)
                    deleted += 1
            return deleted
        return 1


async def test_worker_deadline_exceeded_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    """job 时间预算(1740s)耗尽:条目循环首查即触发 _BatchZipFailure → 失败标记 +
    清双锁 + 零上传(不产半个包)。"""
    a = SimpleNamespace(
        id=uuid.uuid4(), deleted_at=None, filename="a.jpg",
        folder_id=uuid.uuid4(), minio_bucket="ms-proj",
        minio_key="folder-a/a.jpg", size_bytes=10,
        content_type="application/octet-stream", tags={},
    )
    key = "0123456789abcdef"
    token = "tok-deadline"
    user_id = str(uuid.uuid4())
    redis = _WorkerRedis()
    redis.seed(f"batchzip:active:{user_id}", f"{key}:{token}", 2400)
    redis.seed(f"batchzip:keygate:{key}", f"{key}:{token}", 2400)
    redis.seed(
        batch_manifest_key(key),
        json.dumps({"entries": [{"asset_id": str(a.id), "rel_dir": "d"}],
                    "empty_dirs": []}),
        3600,
    )

    class _NoUploadS3:
        def __init__(self) -> None:
            self.uploads = 0

        def upload_file(self, *a: Any, **kw: Any) -> None:
            self.uploads += 1

    s3 = _NoUploadS3()
    monkeypatch.setattr(bd, "boto3", SimpleNamespace(client=lambda *x, **k: s3), raising=False)
    # deadline 检查先于首个 DB 短会话,sessionmaker 不应被触达
    monkeypatch.setattr(bd, "get_sessionmaker", lambda: None, raising=False)
    monkeypatch.setattr(bd, "get_settings", lambda: _mk_settings(), raising=False)
    monkeypatch.setattr(bd, "_JOB_TIME_BUDGET_S", 0, raising=False)
    monkeypatch.setattr(bd, "_prune_stale_tmp", lambda *a: None, raising=False)

    out = await generate_archive_download_zip({"redis": redis}, user_id, token, "ms-proj", key)

    assert out["status"] == "failed"
    assert s3.uploads == 0, "deadline 触发不产包"
    assert redis.alive(batch_fail_key(key)), "失败标记衔接端点 failed/retry 通道"
    assert not redis.alive(f"batchzip:active:{user_id}")
    assert not redis.alive(f"batchzip:keygate:{key}")


# ─── ④ sanitize_zip_segment 补充边界(全点段 / 隐形穿越变体)───────────────────────
def test_sanitize_dot_segments_and_traversal_variants() -> None:
    fb = "fb"
    assert sanitize_zip_segment("..", fb) == fb, "『..』清洗为空回落,穿越拦截"
    assert sanitize_zip_segment(".", fb) == fb
    assert sanitize_zip_segment(".. ..", fb) == fb, "全点空格段清洗为空回落"
    assert sanitize_zip_segment("..a", fb) == "..a", "『..a』非穿越段(非全点)原样保留"
    assert sanitize_zip_segment("a..", fb) == "a", "尾部点去除"
    assert sanitize_zip_segment("a/b", fb) == "a_b", "段内斜杠清洗,不产生嵌套路径"
    assert sanitize_zip_segment("a\\b", fb) == "a_b", "段内反斜杠清洗"
    assert sanitize_zip_segment("CON", fb) == "CON_"
    assert sanitize_zip_segment("com1.zip", fb) == "com1_.zip", "保留名大小写不敏感"
    assert sanitize_zip_segment("nul.jpg", fb) == "nul_.jpg"
    assert len(sanitize_zip_segment("长" * 300, fb)) == 120, "单段 120 字符硬闸"
    assert sanitize_zip_segment("名 .", fb) == "名", "尾部空格+点去除"
