"""整夹/混合多选打包 ZIP — POST /api/v1/folders/archive-download-link 端点层测试
(2026-12-10 PC 方案 §5.3 第 10 条;与 assets.batch-download-link 六步机制同构)。

策略:沿用仓库单元测试惯例(test_download_attachment.py / test_folder_search.py 的
「直调 endpoint + stub 依赖」;不连真 DB / OpenFGA / MinIO / Redis / arq,本机离线可跑):
  - redis 替身按契约语义实现两键 Lua( keygate + active NX 原子落 / token 匹配
    DEL),eval 参数布局按「batchzip:* 键名 + token + TTL」启发式识别(与
    test_batch_download_link.py 同款);
  - db 替身按语句实体 + 是否联表分派(_expand_archive_targets 的五类查询);
  - presign 替身:head_object 以 ClientError 404 模拟 miss,hits 预置命中;
  - 展开/分层 FGA/上限校验在 service(_expand_archive_targets),端点只做轻校验 +
    head 探测 + 锁闸 + enqueue —— 本文件钉死端点六步:resume 轻校验 / ready 回放 +
    聚合签发审计 / manifest 过期重建重派发 / 失败标记与 retry / 用户活动锁 429 /
    keygate 撞闸 retry_after / service 400-403 透传 / as_attachment 透传。
service 纯逻辑与 worker 的覆盖在 test_archive_download_link.py(勿在此重复)。
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from fastapi import HTTPException
from pydantic import ValidationError

from app.routers.folders import archive_download_link
from app.routers.folders import router as folders_router
from app.services.archive_download import (
    ArchiveDownloadLinkIn,
    ArchiveDownloadLinkOut,
    archive_manifest_payload,
)
from app.workers.batch_download import (
    BATCH_URL_TTL,
    KEYGATE_TTL,
    batch_active_key,
    batch_fail_key,
    batch_job_record_key,
    batch_manifest_key,
    batch_object_key,
)


# ─── settings 工厂(照 test_download_attachment.py 惯例)────────────────────────
def mk_settings() -> Any:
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


# ─── 行工厂 ───────────────────────────────────────────────────────────────────
def mk_project() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(), minio_bucket="ms-proj", visibility="public", deleted_at=None,
    )


def mk_folder(project: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id,
        parent_folder_id=None,
        name="素材夹",
        is_sensitive=False,
    )


def mk_asset(name: str, folder: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        deleted_at=None,
        filename=name,
        folder_id=folder.id,
        minio_bucket="ms-proj",
        minio_key=f"素材夹/{name}",
        size_bytes=1024,
        content_type="image/jpeg",
        tags={},
    )


# ─── redis / arq pool 替身(test_batch_download_link.py 同款语义)───────────────
class FakeRedis:
    """redis.asyncio.Redis 替身:str 值 + 惰性过期;eval 按契约语义模拟两键 Lua。"""

    def __init__(self) -> None:
        self.store: dict[str, tuple[str, float]] = {}
        self.enqueued_evals: list[tuple] = []

    def seed(self, name: str, value: str, ttl: int = 600) -> None:
        self.store[name] = (str(value), time.time() + ttl)

    def forget(self, *names: str) -> None:
        for n in names:
            self.store.pop(n, None)

    def alive(self, name: str) -> bool:
        item = self.store.get(name)
        return item is not None and item[1] > time.time()

    async def get(self, name: str) -> str | None:
        item = self.store.get(name)
        if item is None:
            return None
        if item[1] <= time.time():
            self.store.pop(name, None)
            return None
        return item[0]

    async def set(
        self, name: str, value: Any, *, ex: int | None = None, nx: bool = False, **kw: Any
    ) -> bool | None:
        if nx and self.alive(name):
            return None
        self.store[name] = (str(value), time.time() + (ex or 0))
        return True

    async def delete(self, *names: str) -> int:
        n = 0
        for name in names:
            if self.store.pop(name, None) is not None:
                n += 1
        return n

    async def exists(self, *names: str) -> int:
        return sum(1 for n in names if self.alive(n))

    async def ttl(self, name: str) -> int:
        item = self.store.get(name)
        if item is None:
            return -2
        return max(0, int(item[1] - time.time()))

    async def eval(self, script: Any, numkeys: int = 0, *keys_and_args: Any, **kw: Any) -> int:
        self.enqueued_evals.append(tuple(keys_and_args))
        strs = [a for a in keys_and_args if isinstance(a, str)]
        names = [a for a in strs if a.startswith("batchzip:")]
        rest = [a for a in strs if not a.startswith("batchzip:")]
        nums = [int(a) for a in keys_and_args if isinstance(a, int) and not isinstance(a, bool)]
        gate = next((n for n in names if ":keygate:" in n), None)
        active = next((n for n in names if ":active:" in n), None)
        token = rest[-1] if rest else ""
        ttl = nums[0] if nums else None
        if gate and active:
            g, a = self.store.get(gate), self.store.get(active)
            if g is None or a is None:
                # NX 原子落:任一键已存在(且活着)→ 整体失败
                if self.alive(gate) or self.alive(active):
                    return 0
                stamp = time.time() + (ttl or KEYGATE_TTL)
                value = ":".join(rest)
                self.store[gate] = (value, stamp)
                self.store[active] = (value, stamp)
                return 1
            if token and not (token in g[0] and token in a[0]):
                return 0
            if ttl:
                stamp = time.time() + ttl
                self.store[gate] = (g[0], stamp)
                self.store[active] = (a[0], stamp)
            else:
                self.store.pop(gate, None)
                self.store.pop(active, None)
            return 1
        target = names[0] if names else None
        if target is None:
            return 0
        cur = self.store.get(target)
        if cur is None:
            return 0
        if token and token not in cur[0]:
            return 0
        if ttl:
            self.store[target] = (cur[0], time.time() + ttl)
        else:
            self.store.pop(target, None)
        return 1


class FakeArqPool:
    """arq pool 替身:记录 enqueue_job(function, *args, **kwargs)。"""

    def __init__(self) -> None:
        self.enqueued: list[dict[str, Any]] = []

    async def enqueue_job(self, function: str, *args: Any, **kwargs: Any) -> Any:
        self.enqueued.append({"function": function, "args": args, "kwargs": kwargs})
        return SimpleNamespace(job_id=kwargs.get("_job_id"))


# ─── db / 权限 / 审计 / presign 替身 ──────────────────────────────────────────
class FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def scalars(self) -> FakeResult:
        return self

    def all(self) -> list[Any]:
        return list(self._rows)


class ArchiveDB:
    """_expand_archive_targets 用 db 替身:按语句实体 + 是否联表分派五类查询。

    1) select(Folder).join(Project) — 所选夹行(联表项目未删)→ folders;
    2) select(Asset).join(Folder).join(Project) — 显式所选资产行 → assets;
    3) db.get(Project, pid) — 项目行;
    4) select(Folder).where(project_id == pid) — 项目目录树 → folders(单夹扁平世界);
    5) select(Asset).where(folder_id.in_(...)) — 展开目录活跃文件 → assets。
    """

    def __init__(
        self,
        *,
        folders: list[Any],
        assets: list[Any],
        project: SimpleNamespace | None,
    ) -> None:
        from app.db.tables import Asset, Folder, Project

        self._Asset = Asset
        self._Folder = Folder
        self._Project = Project
        self._folders = list(folders)
        self._assets = list(assets)
        self._project = project
        self.executed = 0

    async def get(self, model: Any, pk: Any) -> Any | None:
        if model is self._Project:
            return self._project
        if model is self._Asset:
            return next((a for a in self._assets if a.id == pk), None)
        if model is self._Folder:
            return next((f for f in self._folders if f.id == pk), None)
        return None

    async def execute(self, stmt: Any, *a: Any, **kw: Any) -> FakeResult:
        self.executed += 1
        entity = stmt.column_descriptions[0]["entity"]
        if entity is self._Folder:
            return FakeResult(self._folders)
        if entity is self._Asset:
            return FakeResult(self._assets)
        return FakeResult([])


class StubPermissions:
    """FGA 替身:object_id 命中拒绝集 → False,其余 True;checks 记录入参。"""

    def __init__(self, denied_ids: Any = ()) -> None:
        self.denied = {str(x) for x in denied_ids}
        self.checks: list[dict[str, Any]] = []

    async def check(self, **kw: Any) -> bool:
        self.checks.append(kw)
        return str(kw.get("object_id")) not in self.denied


class StubAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def write(self, **kw: Any) -> None:
        self.events.append({"event_type": kw.get("event_type", "write"), **kw})

    async def signed_url_issued(self, **kw: Any) -> None:
        self.events.append({"event_type": "signed_url_issued", **kw})

    def of_type(self, event_type: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e.get("event_type") == event_type]


class ArchivePresign:
    """presign 替身:hits 为对象 key → LastModified;未命中抛 ClientError(404)。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.head_calls: list[tuple[str, str]] = []
        self.hits: dict[str, datetime] = {}

    def hit(self, keys: list[str], *, age_seconds: int) -> None:
        lm = datetime.now(UTC) - timedelta(seconds=age_seconds)
        for k in keys:
            self.hits[k] = lm

    def head_object(self, bucket: str, key: str) -> dict[str, Any]:
        self.head_calls.append((bucket, key))
        lm = self.hits.get(key)
        if lm is None:
            raise ClientError(
                {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject",
            )
        return {
            "size_bytes": 1,
            "content_type": "application/zip",
            "etag": "e",
            "version_id": None,
            "last_modified": lm,
            "metadata": {"kind": "batch_download_zip"},
        }

    def sign_get_url(
        self,
        bucket: str,
        key: str,
        expires_seconds: int,
        response_content_disposition: str | None = None,
        request_base: str | None = None,
    ) -> str:
        self.calls.append({
            "bucket": bucket,
            "key": key,
            "expires_seconds": expires_seconds,
            "response_content_disposition": response_content_disposition,
            "request_base": request_base,
        })
        return f"https://minio.example/{bucket}/{key}?X-Amz-Signature=fake"


def mk_request(pool: FakeArqPool, redis: FakeRedis) -> Any:
    """直构无 Host 头的 starlette Request(test_download_attachment.py 同款):
    request_base_from 读不到 Host → None 回落静态 endpoint,与断言语义正交;
    redis/arq pool 按上传派发点惯例走 request.app.state。"""
    from starlette.requests import Request

    app_obj = SimpleNamespace(state=SimpleNamespace(arq_pool=pool, redis=redis))
    return Request({
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/folders/archive-download-link",
        "raw_path": b"/api/v1/folders/archive-download-link",
        "query_string": b"",
        "root_path": "",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 54321),
        "headers": [],
        "app": app_obj,
    })


# ─── 单用例世界(一套 stub,多次 POST 复用)─────────────────────────────────────
class ArchiveWorld:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        folders: list[Any] | None = None,
        assets: list[Any] | None = None,
        denied_ids: Any = (),
        is_system_admin: bool = True,
    ) -> None:
        self.monkeypatch = monkeypatch
        self.project = mk_project()
        self.folder = mk_folder(self.project)
        self.folders = list(folders) if folders is not None else [self.folder]
        self.assets = list(assets) if assets is not None else []
        self.redis = FakeRedis()
        self.pool = FakeArqPool()
        self.presign = ArchivePresign()
        self.audit = StubAudit()
        self.permissions = StubPermissions(denied_ids)
        self.user = SimpleNamespace(id=uuid.uuid4(), subject="user:u1")
        self.is_system_admin = is_system_admin
        self.db = ArchiveDB(
            folders=self.folders, assets=self.assets, project=self.project,
        )
        monkeypatch.setattr(
            "app.services.archive_download.get_settings", lambda: mk_settings(),
        )

    def clear_locks(self, key: str) -> None:
        self.redis.forget(f"batchzip:keygate:{key}", f"batchzip:active:{self.user.id}")

    async def post(
        self,
        *,
        folder_ids: Any = (),
        asset_ids: Any = (),
        resume_key: str | None = None,
        retry: bool = False,
        as_attachment: bool = False,
    ) -> Any:
        payload = ArchiveDownloadLinkIn(
            folder_ids=list(folder_ids),
            asset_ids=list(asset_ids),
            as_attachment=as_attachment,
            resume_key=resume_key,
            retry=retry,
        )
        return await archive_download_link(
            mk_request(self.pool, self.redis),
            payload,
            db=self.db,
            permissions=self.permissions,
            presign=self.presign,
            audit=self.audit,
            user=self.user,
            is_system_admin=self.is_system_admin,
            ctx={"request_ip": "127.0.0.1", "user_agent": "pytest"},
        )

    async def post_expect_http(
        self,
        *,
        folder_ids: Any = (),
        asset_ids: Any = (),
        resume_key: str | None = None,
        retry: bool = False,
    ) -> HTTPException:
        with pytest.raises(HTTPException) as ei:
            await self.post(
                folder_ids=folder_ids, asset_ids=asset_ids,
                resume_key=resume_key, retry=retry,
            )
        return ei.value

    def record_of(self, key: str) -> dict[str, Any]:
        raw = self.redis.store.get(batch_job_record_key(str(self.user.id), key))
        assert raw is not None, "作业记录必须已写"
        return json.loads(raw[0])


# ─── 请求校验:同空 422(pydantic 入参约束)────────────────────────────────────
def test_same_empty_selection_rejected() -> None:
    """folder_ids 与 asset_ids 同空 → ValidationError(pydantic 422 上游);单侧放行。"""
    with pytest.raises(ValidationError) as ei:
        ArchiveDownloadLinkIn(folder_ids=[], asset_ids=[])
    assert "folder_ids" in str(ei.value)

    with pytest.raises(ValidationError):
        ArchiveDownloadLinkIn()

    ok = ArchiveDownloadLinkIn(folder_ids=[uuid.uuid4()])
    assert len(ok.folder_ids) == 1


def test_route_registered_literal_not_shadowed() -> None:
    """路由契约:POST /archive-download-link 已注册且 response_model 钉死;本
    router 无裸 POST /{folder_id} 单段路由(字面量路径无遮蔽冲突)。"""
    target = None
    post_paths: list[str] = []
    for route in folders_router.routes:
        path = getattr(route, "path", "")
        methods = {str(m).upper() for m in (getattr(route, "methods", None) or set())}
        if "POST" not in methods:
            continue
        post_paths.append(path)
        if path == "/archive-download-link":
            target = route
    assert target is not None, "POST /archive-download-link 未注册"
    assert target.response_model is ArchiveDownloadLinkOut
    single_param_posts = [
        p for p in post_paths
        if p.count("/") == 1 and p.startswith("/{") and p != "/archive-download-link"
    ]
    assert single_param_posts == [], f"存在遮蔽风险的单段 POST 路由: {single_param_posts}"


# ─── resume 轻校验路径 ─────────────────────────────────────────────────────────
async def test_resume_missing_record_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """作业记录缺失/过期/跨用户 → 400,不入队。"""
    w = ArchiveWorld(monkeypatch, assets=[])
    err = await w.post_expect_http(folder_ids=[uuid.uuid4()], resume_key="deadbeef")
    assert err.status_code == 400
    assert "打包作业不存在或已过期" in str(err.detail)
    assert w.pool.enqueued == []


async def test_resume_selection_mismatch_400(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """selection_sig 与记录不一致 → 400(轻校验第一闸)。"""
    f = mk_folder(mk_project())
    a1 = SimpleNamespace(
        id=uuid.uuid4(), deleted_at=None, filename="a.jpg", folder_id=f.id,
        minio_bucket="ms-proj", minio_key="素材夹/a.jpg", size_bytes=10, tags={},
    )
    w = ArchiveWorld(monkeypatch, folders=[f], assets=[a1])

    first = await w.post(folder_ids=[f.id])
    key = first.key
    assert first.status == "packing"

    a2 = SimpleNamespace(
        id=uuid.uuid4(), deleted_at=None, filename="b.jpg", folder_id=f.id,
        minio_bucket="ms-proj", minio_key="素材夹/b.jpg", size_bytes=10, tags={},
    )
    w.assets.append(a2)
    w.db = ArchiveDB(folders=[f], assets=w.assets, project=w.project)
    err = await w.post_expect_http(
        folder_ids=[f.id], asset_ids=[a2.id], resume_key=key,
    )
    assert err.status_code == 400
    assert "选中集与打包作业不一致" in str(err.detail)


# ─── 首次创建路径:记录 + manifest + enqueue ───────────────────────────────────
async def test_first_post_packing_writes_record_manifest_and_enqueues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """首次 POST:全量展开 → 写作业记录 + manifest → head miss → 抢锁 → enqueue
    generate_archive_download_zip(user_id, token, bucket, key)→ packing。"""
    p = mk_project()
    f = mk_folder(p)
    a1 = mk_asset("a.jpg", f)
    a2 = mk_asset("b.jpg", f)
    w = ArchiveWorld(monkeypatch, folders=[f], assets=[a1, a2])

    out = await w.post(folder_ids=[f.id])
    assert out.status == "packing"
    key = out.key
    assert len(key) == 16, "key 为 16 位内容摘要形态"
    assert out.retry_after_seconds is None
    assert out.url is None and out.expires_in is None

    # 作业记录:selection_sig / entries(升序 rel_dir)/ total_files / empty_dirs
    record = w.record_of(key)
    assert record["selection_sig"] == {"f": [str(f.id)], "a": []}
    assert record["bucket"] == "ms-proj"
    assert record["total_files"] == 2
    assert record["empty_dirs"] == []
    expected_ids = sorted([str(a1.id), str(a2.id)])
    assert [e[0] for e in record["entries"]] == expected_ids
    assert all(e[1] == "素材夹" for e in record["entries"])
    assert record["skipped_no_permission"] == []
    assert record["skipped_missing_count"] == 0

    # manifest:worker 只认 archive_manifest_payload 形态
    manifest_raw = w.redis.store.get(batch_manifest_key(key))
    assert manifest_raw is not None
    assert json.loads(manifest_raw[0]) == archive_manifest_payload(
        [(aid, "素材夹") for aid in expected_ids], [],
    )

    # enqueue:function + 入参 + epoch 后缀 _job_id;锁两键已落
    assert len(w.pool.enqueued) == 1
    job = w.pool.enqueued[0]
    assert job["function"] == "generate_archive_download_zip"
    uid = str(w.user.id)
    assert job["args"][:1] == (uid,)
    assert job["args"][2:] == ("ms-proj", key)
    assert job["kwargs"]["_job_id"].startswith(f"{key}:")
    assert w.redis.alive(f"batchzip:keygate:{key}")
    assert w.redis.alive(batch_active_key(uid))


# ─── 缓存命中 ready:回放 + 聚合签发审计 ────────────────────────────────────────
async def test_cache_hit_ready_replays_and_audits(monkeypatch: pytest.MonkeyPatch) -> None:
    """head 命中且 <6h → ready:url/filename/total_files/skipped 按记录回放,
    expires_in = 剩余寿命收缩;单条聚合 signed_url_issued(kind=archive_zip +
    folder_ids + asset_count);packing 阶段不写签发审计。"""
    p = mk_project()
    f = mk_folder(p)
    a1 = mk_asset("a.jpg", f)
    a2 = mk_asset("b.jpg", f)
    w = ArchiveWorld(monkeypatch, folders=[f], assets=[a1, a2])

    first = await w.post(folder_ids=[f.id])
    key = first.key
    assert first.status == "packing"
    assert w.audit.of_type("signed_url_issued") == [], "packing 不得写 signed_url_issued"

    filename = w.record_of(key)["filename"]
    w.presign.hit([batch_object_key(key)], age_seconds=3600)
    w.clear_locks(key)

    ready = await w.post(folder_ids=[f.id], resume_key=key, as_attachment=True)

    assert ready.status == "ready"
    assert ready.key == key
    assert ready.url == f"https://minio.example/ms-proj/{batch_object_key(key)}?X-Amz-Signature=fake"
    assert ready.expires_in == BATCH_URL_TTL - 3600
    assert ready.filename == filename
    assert ready.total_files == 2
    assert ready.skipped_no_permission == []
    assert ready.skipped_no_permission_count == 0

    sign = w.presign.calls[-1]
    assert sign["expires_seconds"] == ready.expires_in
    assert sign["response_content_disposition"] is not None
    assert "attachment" in str(sign["response_content_disposition"])

    issued = w.audit.of_type("signed_url_issued")
    assert len(issued) == 1, "ready 只写一条聚合签发审计"
    details = issued[0]["details"]
    assert details["kind"] == "archive_zip"
    assert details["folder_ids"] == [str(f.id)]
    assert details["asset_count"] == 2
    assert issued[0]["target_minio_key"] == batch_object_key(key)


async def test_ready_as_attachment_false_keeps_inline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """as_attachment 缺省 False → 不带 Content-Disposition(inline 预览语义)。"""
    p = mk_project()
    f = mk_folder(p)
    a = mk_asset("a.jpg", f)
    w = ArchiveWorld(monkeypatch, folders=[f], assets=[a])

    first = await w.post(folder_ids=[f.id])
    key = first.key
    w.presign.hit([batch_object_key(key)], age_seconds=60)
    w.clear_locks(key)

    ready = await w.post(folder_ids=[f.id], resume_key=key)
    assert ready.status == "ready"
    assert w.presign.calls[-1]["response_content_disposition"] is None


# ─── manifest 过期重建 → 重派发 ────────────────────────────────────────────────
async def test_manifest_expired_rebuilt_then_redispatched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """resume + head miss + manifest 过期 → 用记录 entries/empty_dirs 重建清单后
    重派发(归档 job 只认 manifest,缺失必失败);_job_id 带 epoch 序号不重复。"""
    p = mk_project()
    f = mk_folder(p)
    a = mk_asset("a.jpg", f)
    w = ArchiveWorld(monkeypatch, folders=[f], assets=[a])

    first = await w.post(folder_ids=[f.id])
    key = first.key
    first_job_id = w.pool.enqueued[0]["kwargs"]["_job_id"]

    w.redis.forget(batch_manifest_key(key))
    w.clear_locks(key)

    again = await w.post(folder_ids=[f.id], resume_key=key)
    assert again.status == "packing"
    assert again.key == key

    manifest_raw = w.redis.store.get(batch_manifest_key(key))
    assert manifest_raw is not None, "重派发前必须重建 manifest"
    record = w.record_of(key)
    assert json.loads(manifest_raw[0]) == archive_manifest_payload(
        [(aid, rel) for aid, rel in record["entries"]], record["empty_dirs"],
    )
    assert len(w.pool.enqueued) == 2
    job = w.pool.enqueued[1]
    assert job["function"] == "generate_archive_download_zip"
    assert job["args"][2:] == ("ms-proj", key)
    assert job["kwargs"]["_job_id"] != first_job_id, "epoch 序号 _job_id 必不重复"


# ─── 失败标记 → failed 短路;retry:true 清标记重派 ─────────────────────────────
async def test_fail_marker_failed_then_retry_redispatches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    p = mk_project()
    f = mk_folder(p)
    a = mk_asset("a.jpg", f)
    w = ArchiveWorld(monkeypatch, folders=[f], assets=[a])

    first = await w.post(folder_ids=[f.id])
    key = first.key
    w.redis.seed(batch_fail_key(key), "RuntimeError: boom", 600)
    w.clear_locks(key)

    failed = await w.post(folder_ids=[f.id], resume_key=key)
    assert failed.status == "failed"
    assert len(w.pool.enqueued) == 1, "failed 短路不入队"

    retry = await w.post(folder_ids=[f.id], resume_key=key, retry=True)
    assert retry.status == "packing"
    assert not w.redis.alive(batch_fail_key(key)), "retry:true 必须清失败标记"
    assert len(w.pool.enqueued) == 2


# ─── 用户活动锁:同 key packing 不重入队;异 key 429;keygate 撞闸 retry_after ──
async def test_same_key_active_lock_packing_no_reenqueue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """per-user 锁 value 前缀 == key(本批 job 在跑)→ packing 不重入队。"""
    p = mk_project()
    f = mk_folder(p)
    a = mk_asset("a.jpg", f)
    w = ArchiveWorld(monkeypatch, folders=[f], assets=[a])

    first = await w.post(folder_ids=[f.id])
    key = first.key
    assert w.redis.alive(batch_active_key(str(w.user.id))), "首次 POST 已落锁"

    again = await w.post(folder_ids=[f.id], resume_key=key)
    assert again.status == "packing"
    assert len(w.pool.enqueued) == 1, "锁即去重闸:同 key 轮询不得重入队"


async def test_cross_key_active_lock_429(monkeypatch: pytest.MonkeyPatch) -> None:
    """per-user 锁 value 前缀 != key(异 key 打包中)→ 429,不入队。"""
    p = mk_project()
    f = mk_folder(p)
    a = mk_asset("a.jpg", f)
    w = ArchiveWorld(monkeypatch, folders=[f], assets=[a])

    first = await w.post(folder_ids=[f.id])
    key = first.key
    w.clear_locks(key)
    w.redis.seed(
        batch_active_key(str(w.user.id)), "deadbeeff00dface:other-token", KEYGATE_TTL,
    )

    err = await w.post_expect_http(folder_ids=[f.id], resume_key=key)
    assert err.status_code == 429
    assert "已有打包任务进行中" in str(err.detail)
    assert len(w.pool.enqueued) == 1


async def test_keygate_collision_packing_with_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """跨用户同 key 打包期撞 per-key 闸(锁 Lua 返 0、active 缺失)→ packing +
    retry_after_seconds = keygate 剩余寿命,不 enqueue。"""
    p = mk_project()
    f = mk_folder(p)
    a = mk_asset("a.jpg", f)
    w = ArchiveWorld(monkeypatch, folders=[f], assets=[a])

    first = await w.post(folder_ids=[f.id])
    key = first.key
    w.clear_locks(key)
    w.redis.seed(f"batchzip:keygate:{key}", f"{key}:other-token", KEYGATE_TTL)

    out = await w.post(folder_ids=[f.id], resume_key=key)
    assert out.status == "packing"
    assert out.retry_after_seconds is not None and out.retry_after_seconds > 0
    assert len(w.pool.enqueued) == 1


# ─── service 400 / 403 透传(端点不重复包一层)─────────────────────────────────
async def test_service_400_missing_rows_passthrough(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """所选目标全部不存在/已删 → service 400 原样透传,不入队不写记录。"""
    w = ArchiveWorld(monkeypatch, folders=[], assets=[])
    err = await w.post_expect_http(folder_ids=[uuid.uuid4()])
    assert err.status_code == 400
    assert "所选目标不存在或已删除" in str(err.detail)
    assert w.pool.enqueued == []
    assert w.audit.events == []


async def test_service_403_all_denied_passthrough_and_denied_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """全 denied → service 403 透传 + denied 首评逐条 download_denied 审计
    (kind=archive_zip,SETNX 去重:同选集二次 POST 不重写)。"""
    p = mk_project()
    f = mk_folder(p)
    a1 = mk_asset("a.jpg", f)
    a2 = mk_asset("b.jpg", f)
    w = ArchiveWorld(
        monkeypatch, folders=[f], assets=[a1, a2],
        denied_ids={f.id, a1.id, a2.id}, is_system_admin=False,
    )

    err = await w.post_expect_http(folder_ids=[f.id])
    assert err.status_code == 403
    assert "所选内容均无下载权限" in str(err.detail)
    assert w.pool.enqueued == [], "全 denied 不得入队"

    denied_events = w.audit.of_type("download_denied")
    assert len(denied_events) == 2, "denied 首评按资产行逐条审计"
    assert {str(e["target_asset_id"]) for e in denied_events} == {str(a1.id), str(a2.id)}
    assert all(e["details"]["kind"] == "archive_zip" for e in denied_events)

    # 同选集二次 POST:SETNX 去重,不重写审计(仍 403)
    err2 = await w.post_expect_http(folder_ids=[f.id])
    assert err2.status_code == 403
    assert len(w.audit.of_type("download_denied")) == 2


# ─── key 收敛:权限翻转 → 新 key 走新批(resume 仍可用)────────────────────────
async def test_permission_flip_converges_to_new_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """ready 复检发现内容翻转(新增资产入包)→ 换新 key 补记录/manifest 并按新
    批处理(head miss → packing),响应带新 key。"""
    p = mk_project()
    f = mk_folder(p)
    a1 = mk_asset("a.jpg", f)
    w = ArchiveWorld(monkeypatch, folders=[f], assets=[a1])

    first = await w.post(folder_ids=[f.id])
    old_key = first.key

    a2 = mk_asset("b.jpg", f)
    w.assets.append(a2)
    w.db = ArchiveDB(folders=[f], assets=w.assets, project=w.project)

    w.presign.hit([batch_object_key(old_key)], age_seconds=60)
    w.clear_locks(old_key)

    out = await w.post(folder_ids=[f.id], resume_key=old_key)
    assert out.status == "packing"
    new_key = out.key
    assert new_key != old_key, "包内容变化必须换新 key"

    record = w.record_of(new_key)
    assert record["total_files"] == 2
    assert w.redis.store.get(batch_manifest_key(new_key)) is not None
    assert len(w.pool.enqueued) == 2, "新 key 按新批派发"
    assert w.pool.enqueued[1]["args"][2:] == ("ms-proj", new_key)
