"""批量签名 / complete 幂等 / status 三态 / TTL 默认 — iOS 后台上传离线单测。

需求:docs/qdev/2026-12-01-ios-bg-enqueue.md §8.1 S-T1~S-T13(契约 §5.1-§5.4)。
离线不连 DB / OpenFGA / MinIO / 真 Redis:最小 FastAPI + assets router +
dependency_overrides(范式 test_notifications_router.py;S-T12 不 override 认证依赖
同款);presign 替身照 test_upload_ownership.py;Settings 构造照 test_sign_part_ttl.py;
元数据用 tests/helpers/fake_redis.py FakeRedis + 真 upload_meta(§7 键契约)。
批量端点按 §5.1:GET /uploads/{id}/parts。
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.db.session import get_db
from app.deps import CurrentUser, get_audit, get_current_user, get_is_system_admin, get_permissions
from app.routers import assets as assets_router
from app.services.upload_meta import save_upload_meta, upload_meta_key
from app.settings import Settings
from tests.helpers.fake_redis import FakeRedis

USER_ID, OTHER_ID, FOLDER_ID, PROJECT_ID = (uuid.uuid4() for _ in range(4))
BUCKET, KEY, UPLOAD_ID = "ms-proj", "folder-a/clip.mp4", "up-batch-1"
SIZE, PART_SIZE = 50 * 1024 * 1024, 16 * 1024 * 1024  # 50MB → ceil(size/16MB) = 4 片


def mk_settings(**overrides: object) -> Settings:
    """最小必填字段凑 Settings(与 test_sign_part_ttl.mk_settings 同款,不触 .env)。"""
    base: dict[str, object] = {
        "env": "test", "db_url": "postgresql+asyncpg://u:p@localhost/db",
        "redis_url": "redis://localhost:6379/0", "minio_access_key": "k",
        "minio_secret_key": "s", "openfga_store_id": "01TEST", "session_jwt_secret": "t",
        "minio_endpoint_internal": "http://minio:9000", "minio_endpoint_public": "http://x:9000",
        "openfga_api_url": "http://openfga:8080", "web_app_base_url": "http://localhost/w/"}
    return Settings(**{**base, **overrides})  # type: ignore[arg-type]


class FakePresign:
    """presign 替身:批量签名只产 URL;complete/head/list_parts 按剧本演。"""
    def __init__(self) -> None:
        self.dead_sessions: set[str] = set()   # 已死会话(重复 complete / gone)
        self.part_calls: list[int] = []        # sign_part_url 收到的 part_number
        self.abort_calls: list[tuple[str, str, str]] = []  # P1-2b:abort 调用记录
        # P1-2b:剧本化分片(缺省 None 走下方默认,默认合计 = SIZE,与登记自洽)
        self.parts_return: list[dict[str, Any]] | None = None
        # P2-2:剧本化 list_parts 异常(非 NoSuchUpload ClientError → 503 归一)
        self.list_parts_error: Exception | None = None

    def sign_part_url(self, bucket: str, key: str, upload_id: str, part_number: int,
                      expires_seconds: int = 0, request_base: str | None = None) -> str:
        self.part_calls.append(part_number)
        return f"https://minio.example/{bucket}/{key}?partNumber={part_number}&sig=fake"

    def complete_multipart_upload(self, bucket: str, key: str, upload_id: str,
                                  parts: list[dict[str, Any]]) -> dict[str, Any]:
        if upload_id in self.dead_sessions:  # 会话已死(重复提交/被 abort)
            raise ClientError({"Error": {"Code": "NoSuchUpload"}}, "CompleteMultipartUpload")
        return {"location": None, "etag": "d41d8", "version_id": None}

    def head_object(self, bucket: str, key: str) -> dict[str, Any]:
        return {"size_bytes": SIZE, "content_type": "video/mp4", "etag": "d41d8",
                "version_id": None, "last_modified": None, "metadata": {}}

    def abort_multipart_upload(self, bucket: str, key: str, upload_id: str) -> None:
        self.abort_calls.append((bucket, key, upload_id))

    def list_parts(self, bucket: str, key: str, upload_id: str) -> list[dict[str, Any]]:
        if upload_id in self.dead_sessions:
            raise ClientError({"Error": {"Code": "NoSuchUpload"}}, "ListParts")
        if self.list_parts_error is not None:  # P2-2:非 NoSuchUpload 剧本
            raise self.list_parts_error
        if self.parts_return is not None:
            return self.parts_return
        return [{"PartNumber": 1, "Size": PART_SIZE, "ETag": '"aaa"'},
                {"PartNumber": 2, "Size": SIZE - PART_SIZE, "ETag": '"bbb"'}]


def mk_db(row: Any, asset: Any | None = None) -> Any:
    """db 替身:get 按 model 区分(Folder 走 ns.folder 晚绑定,用例可置 None
    模拟夹已删,P2-3;Project 等其余回 row 字段并集);scalar 返回幂等/status 命中行。"""
    added: list[Any] = []
    async def get(model: Any, pk: Any) -> Any:
        if getattr(model, "__name__", "") == "Folder":
            return ns.folder  # 晚绑定:用例事后 ctx.db.folder=None 即生效
        return row
    async def scalar(stmt: Any) -> Any: return ns.asset  # 晚绑定:用例事后 ctx.db.asset=... 即生效
    async def commit() -> None: pass
    async def refresh(obj: Any) -> None:
        obj.created_at = obj.created_at or datetime.now(UTC)
        obj.media_metadata, obj.tags, obj.user_labels = {}, {}, []
    ns = SimpleNamespace(get=get, scalar=scalar, add=added.append, commit=commit,
                         refresh=refresh, added=added, asset=asset, folder=row)
    return ns


def mk_services(check_result: bool = True) -> Any:
    """permissions / audit 合并替身(两个依赖各取所需,互不干扰);P2-3 用例
    传 check_result=False 模拟无 can_read。"""
    async def check(**kw: Any) -> bool: return check_result
    async def bootstrap_asset(**kw: Any) -> None: pass
    async def upload(**kw: Any) -> None: pass
    return SimpleNamespace(check=check, bootstrap_asset=bootstrap_asset, upload=upload)


def mk_asset(uploader_id: uuid.UUID = USER_ID) -> Any:
    """预置已入库资产(幂等判定 / status completed 命中行),AssetOut 字段并集。"""
    return SimpleNamespace(
        id=uuid.uuid4(), folder_id=FOLDER_ID, filename="clip.mp4", minio_bucket=BUCKET,
        minio_key=KEY, etag="d41d8", minio_version_id=None, size_bytes=SIZE,
        content_type="video/mp4", uploader_id=uploader_id, notes=None, deleted_at=None,
        created_at=datetime(2026, 12, 1, tzinfo=UTC), tags={}, user_labels=[])


async def seed_meta(redis: Any, upload_id: str = UPLOAD_ID, user_id: str = str(USER_ID),
                    size_bytes: int = SIZE) -> None:
    """走真 upload_meta.save 写会话元数据(create 端点将照此接入;§7 键契约)。
    P2-9 后 meta 结构 = bucket/key/user_id/size_bytes(folder_id 死字段已删,
    save_upload_meta 签名同步收窄 —— 既有用例适配)。"""
    await save_upload_meta(redis, upload_id, bucket=BUCKET, key=KEY,
                           user_id=user_id, size_bytes=size_bytes)


@pytest.fixture
async def ctx(monkeypatch: pytest.MonkeyPatch):
    """最小 FastAPI + assets router:全依赖替身 + FakeRedis(不跑 lifespan,零外部依赖)。"""
    settings = mk_settings()
    monkeypatch.setattr("app.routers.assets.get_settings", lambda: settings)
    presign, redis = FakePresign(), FakeRedis()
    db = mk_db(SimpleNamespace(id=FOLDER_ID, minio_prefix="folder-a/", is_sensitive=False,
                               project_id=PROJECT_ID, minio_bucket=BUCKET))
    app = FastAPI()
    app.include_router(assets_router.router, prefix="/api/v1/assets")
    app.state.presign = presign  # get_presign 从 state 取(test_upload_ownership 同款)
    app.state.redis = redis
    app.state.arq_pool = SimpleNamespace()  # complete 缩略图派发兜底(fire-and-forget)
    async def override_db():
        yield db
    async def override_user():
        return CurrentUser(id=USER_ID, name="tester")
    async def override_audit():
        yield mk_services()
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    app.dependency_overrides[get_is_system_admin] = lambda: False
    app.dependency_overrides[get_permissions] = lambda: mk_services()
    app.dependency_overrides[get_audit] = override_audit
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield SimpleNamespace(client=ac, presign=presign, db=db, redis=redis,
                              settings=settings, app=app)  # P2-3 用例按需再 override 依赖


async def _parts(client: Any, **params: Any):
    return await client.get(f"/api/v1/assets/uploads/{UPLOAD_ID}/parts", params={
        "bucket": params.pop("bucket", BUCKET), "key": params.pop("key", KEY), **params})


async def _complete(client: Any, upload_id: str = UPLOAD_ID):
    return await client.post(f"/api/v1/assets/uploads/{upload_id}/complete", json={
        "upload_id": upload_id, "folder_id": str(FOLDER_ID), "bucket": BUCKET, "key": KEY,
        "parts": [{"partNumber": 1, "etag": "aaa"}, {"partNumber": 2, "etag": "bbb"}]})


async def _status(client: Any):
    return await client.get(f"/api/v1/assets/uploads/{UPLOAD_ID}/status", params={
        "bucket": BUCKET, "key": KEY})


async def test_batch_sign_count4_returns_4_urls(ctx: Any) -> None:
    """S-T1:count=4 → 4 条 url、part_number 1..4、expires_in=配置值。"""
    await seed_meta(ctx.redis)
    r = await _parts(ctx.client, start=1, count=4)
    assert r.status_code == 200, r.text
    assert [u["part_number"] for u in r.json()["urls"]] == [1, 2, 3, 4]
    assert ctx.presign.part_calls == [1, 2, 3, 4]
    assert r.json()["expires_in"] == ctx.settings.presigned_part_ttl_seconds


async def test_batch_sign_count_65_rejected_400(ctx: Any) -> None:
    """S-T2:count=65 超上界(契约 1-64)→ 400。"""
    await seed_meta(ctx.redis)
    assert (await _parts(ctx.client, count=65)).status_code == 400


async def test_batch_sign_start_0_rejected_400(ctx: Any) -> None:
    """S-T2:start=0 越界(契约 start ≥ 1)→ 400。"""
    await seed_meta(ctx.redis)
    assert (await _parts(ctx.client, start=0)).status_code == 400


async def test_batch_sign_bucket_mismatch_409(ctx: Any) -> None:
    """S-T3:bucket 与 create 登记不一致 → 409(不泄露登记细节)。"""
    await seed_meta(ctx.redis)
    assert (await _parts(ctx.client, bucket="other-bucket")).status_code == 409


async def test_batch_sign_no_meta_409(ctx: Any) -> None:
    """S-T4:会话未 create(元数据键不存在)→ 409。"""
    assert (await _parts(ctx.client)).status_code == 409


async def test_complete_first_time_200(ctx: Any) -> None:
    """S-T5:首次 complete → 200 + AssetOut;会话元数据随 complete 删除(§7)。"""
    await seed_meta(ctx.redis)
    r = await _complete(ctx.client)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == str(ctx.db.added[0].id)
    assert await ctx.redis.get(upload_meta_key(UPLOAD_ID)) is None  # complete 删键


async def test_complete_repeat_same_uploader_idempotent_200(ctx: Any) -> None:
    """S-T6:重复 complete(死会话 ∧ 资产在 ∧ 同 uploader ∧ size 匹配)→ 200 同 id。"""
    ctx.presign.dead_sessions.add(UPLOAD_ID)
    ctx.db.asset = mk_asset()
    r = await _complete(ctx.client)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == str(ctx.db.asset.id)


async def test_complete_repeat_other_uploader_409(ctx: Any) -> None:
    """S-T7:重复 complete 但资产 uploader 不同 → 409(防认领他人成品)。"""
    ctx.presign.dead_sessions.add(UPLOAD_ID)
    ctx.db.asset = mk_asset(uploader_id=OTHER_ID)
    assert (await _complete(ctx.client)).status_code == 409


async def test_complete_repeat_asset_missing_409(ctx: Any) -> None:
    """S-T8:重复 complete 但资产不存在(被 abort)→ 409。"""
    ctx.presign.dead_sessions.add(UPLOAD_ID)
    assert (await _complete(ctx.client)).status_code == 409


async def test_status_open_lists_parts(ctx: Any) -> None:
    """S-T9:open 态;parts 快照 + expected_parts 按 ceil(size/16MB) 回填(50MB → 4)。"""
    await seed_meta(ctx.redis)
    r = await _status(ctx.client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "open" and body["asset"] is None
    assert [(p["part_number"], p["size"], p["etag"]) for p in body["parts"]] == [
        (1, PART_SIZE, '"aaa"'), (2, SIZE - PART_SIZE, '"bbb"')]  # 默认分片合计=SIZE(P1-2b 自洽)
    assert body["expected_parts"] == 4  # ceil(50MB / 16MB)


async def test_status_completed_returns_asset(ctx: Any) -> None:
    """S-T10:资产已入库 → state=completed 且 asset 非空(回同一 asset id)。"""
    ctx.db.asset = mk_asset()
    r = await _status(ctx.client)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "completed"
    assert r.json()["asset"]["id"] == str(ctx.db.asset.id)


async def test_status_gone_when_no_session_no_asset(ctx: Any) -> None:
    """S-T11:会话死(NoSuchUpload)∧ 无资产 → state=gone。"""
    ctx.presign.dead_sessions.add(UPLOAD_ID)
    r = await _status(ctx.client)
    assert r.status_code == 200, r.text
    assert r.json() == {"state": "gone", "asset": None, "parts": [], "expected_parts": None}


async def test_status_requires_auth_401(monkeypatch: pytest.MonkeyPatch) -> None:
    """S-T12:未登录 → 真 get_current_user 401(不 override 认证,同 notifications 用例)。"""
    monkeypatch.setattr("app.deps.get_settings", lambda: mk_settings())
    app = FastAPI()
    app.include_router(assets_router.router, prefix="/api/v1/assets")
    app.state.presign = SimpleNamespace()  # user 依赖先于 401 解析,须先可解析
    app.state.auth = SimpleNamespace()  # 未认证路径 touch 而不调用其方法
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r = await _status(ac)
    assert r.status_code == 401, r.text


def test_presigned_part_ttl_default_6h() -> None:
    """S-T13:presigned_part_ttl_seconds 默认 7200 → 21600(6h;.env 可覆盖)。"""
    assert mk_settings().presigned_part_ttl_seconds == 21600


async def test_complete_size_mismatch_aborts_409(ctx: Any) -> None:
    """P1-2b:meta 在 ∧ 服务端分片字节和≠登记 size → 409 + 半成品被 abort 清场。
    探针实证形态:对账 expectedParts=null 时只传 1/N 片补 complete,后端不再照单全收。"""
    await seed_meta(ctx.redis)
    ctx.presign.parts_return = [  # 2 片合计 50MB+1024 ≠ 登记 50MB(半截 + 脏分片同形)
        {"PartNumber": 1, "Size": PART_SIZE, "ETag": '"aaa"'},
        {"PartNumber": 2, "Size": 1024, "ETag": '"bbb"'}]
    r = await _complete(ctx.client)
    assert r.status_code == 409, r.text
    assert "上传内容不完整" in r.json()["detail"]
    assert ctx.presign.abort_calls == [(BUCKET, KEY, UPLOAD_ID)]  # 半成品已清场
    assert not ctx.db.added  # 未落库(无半截资产)


async def test_complete_meta_missing_degrades_pass(ctx: Any) -> None:
    """P1-2b:meta 缺失(写失败被吞/7 天过期/Redis 逐键)→ 跳过复核照旧 200
    (complete 正向关键路径缺证据放行,降级不阻断);且不误清场。"""
    r = await _complete(ctx.client)  # 不 seed_meta
    assert r.status_code == 200, r.text
    assert ctx.presign.abort_calls == []


# ─── P2 遗留修复(2026-12-01 专职测试轮)─────────────────────────────────────

async def test_batch_sign_part_number_over_expected_400(ctx: Any) -> None:
    """P2-1:1 片会话签 start=2 → 400,detail 带实际片数(客户端据此重签)。"""
    await seed_meta(ctx.redis, size_bytes=1024)  # ceil(1024/16MB)=1 片会话
    r = await _parts(ctx.client, start=2)
    assert r.status_code == 400, r.text
    assert "该会话共 1 片" in r.json()["detail"]


async def test_batch_sign_other_user_403(ctx: Any) -> None:
    """P2-9:meta.user_id ≠ 当前 user → 403(同租户他用户不可签他人会话)。"""
    await seed_meta(ctx.redis, user_id=str(OTHER_ID))
    assert (await _parts(ctx.client)).status_code == 403


async def test_status_clienterror_normalized_503(ctx: Any) -> None:
    """P2-2:list_parts 抛非 NoSuchUpload 的 ClientError → 归一 503(不再裸 500)。"""
    ctx.presign.list_parts_error = ClientError(
        {"Error": {"Code": "AccessDenied"}}, "ListParts")
    r = await _status(ctx.client)
    assert r.status_code == 503, r.text
    assert "上传状态查询失败" in r.json()["detail"]


async def test_status_completed_requires_read_permission_403(ctx: Any) -> None:
    """P2-3:completed 命中须 can_read —— fake check 恒 False:非 admin 403、
    系统 admin 直通 200(直通路径不调 check,同一 fake 两条路径)。"""
    ctx.db.asset = mk_asset()
    ctx.app.dependency_overrides[get_permissions] = lambda: mk_services(check_result=False)
    r = await _status(ctx.client)
    assert r.status_code == 403, r.text
    assert "无权查看该资产" in r.json()["detail"]
    ctx.app.dependency_overrides[get_is_system_admin] = lambda: True  # admin 直通
    r = await _status(ctx.client)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "completed"


async def test_status_completed_folder_deleted_404(ctx: Any) -> None:
    """P2-3:completed 命中但所属 folder 已删 → 404(无法确认访问权限)。"""
    ctx.db.asset = mk_asset()
    ctx.db.folder = None
    r = await _status(ctx.client)
    assert r.status_code == 404, r.text
    assert "文件夹已删除" in r.json()["detail"]
