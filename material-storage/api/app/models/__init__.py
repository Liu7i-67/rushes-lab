"""Pydantic API I/O models — Phase B-2 first batch。"""
from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ProjectRole Literal 定义处(permissions.py 只 import settings/openfga_sdk,无循环依赖)
from app.services.permissions import ProjectRole

# ClaimStatus 三态(member-claim,2026-12-07)定义处在 services/user_module_access
# (与 evaluate_claim_status 同文件,搜索/认领读写共用同一口径;import 侧无循环依赖)
from app.services.user_module_access import ClaimStatus


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ─── projects ─────────────────────────────────────────────────────────────────
class InitialGrantIn(BaseModel):
    """新建项目初始授权条目(方案 §3.1)。

    user 需存在且 active / group 需存在(存在性校验在 create_project 前置,
    400 指明第几条);roles 非空在 Pydantic 层拦(422),去重 + 固定顺序落在
    create_project 路由内(PROJECT_ROLES 常量在 routers,models 层不 import)。
    """

    kind: Literal["user", "group"]
    id: uuid.UUID                      # user: users.id(需 active);group: groups.id(需存在)
    roles: list[ProjectRole] = Field(..., min_length=1)


class ArtistAccountIn(BaseModel):
    """内嵌开通艺人账号(组长建项目同步建号,方案 §4.1)。字段约束与 UserCreateIn 同款。"""

    username: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    name: str = Field(..., min_length=1, max_length=128)

    @field_validator("name")
    @classmethod
    def _name_format(cls, v: str | None) -> str | None:
        # 复用 UserCreateIn 同款校验器(:482-493):strip + 拒绝全空白,
        # 防止纯空格姓名过 422
        return _validate_name_format(v)


class ProjectCreateIn(BaseModel):
    code: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-z0-9][a-z0-9\-]*$")
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    # 留空 = 用 user.organization_id 或 settings.default_organization_id
    organization_id: uuid.UUID | None = None
    # 2026-10-22(第四批):S3 桶名口径(小写字母/数字/连字符,3-63,首尾非连字符)。
    # 前端两端已改单选下拉(唯一 ms-dev),此约束是 API 直调兜底 —— 任意桶名会
    # 创建成功但首次上传即 NoSuchBucket 500,且项目 bucket 无 API 可改。
    minio_bucket: str = Field(
        ..., min_length=3, max_length=63, pattern=r"^[a-z0-9][a-z0-9\-]*[a-z0-9]$"
    )
    # 必填:指派的项目 admin(系统 admin 创建,需要明确指派 sub-admin;
    # 可以是自己 = me.id;UI 默认填创建者)
    admin_user_id: uuid.UUID = Field(..., description="项目管理员的 users.id UUID")
    # 新建项目初始授权(可选;方案 §3.1):不传 / 空 = 现行为完全不变
    initial_grants: list[InitialGrantIn] | None = None
    # 目录模板(可选;方案 §4.2):不传 / null = 现行为完全不变(零回归);
    # 传入则在建项目后把模板条目物化为 folders(模板不存在 / 跨 org → 400)
    folder_template_id: uuid.UUID | None = None
    # 内嵌开通艺人账号(可选;艺人账号内嵌方案 §4.1):不传 / null = 纯项目创建
    # (现状行为);传入则在项目建成后同步开通账号并入「艺人」组、授项目三角色
    artist_account: ArtistAccountIn | None = None


class AdminBrief(BaseModel):
    user_id: str
    name: str


class ProjectOut(ORMModel):
    id: uuid.UUID
    code: str
    name: str
    description: str | None
    organization_id: uuid.UUID
    minio_bucket: str
    visibility: str       # public / private / stealth
    is_archived: bool
    created_at: datetime
    admins: list[AdminBrief] = []
    # 当前 user 在本项目的有效 role 列表(单 user 可有多 role,如 admin+uploader);
    # ['admin'|'uploader'|'downloader'|'viewer'];空 = 仅靠 visibility=public 见
    my_roles: list[str] = []
    # user 私有置顶标记(项目置顶,2026-10-28):列表与详情 GET /projects/{id} 均由
    # 路由层按当前 user 批量回填;ProjectCreatedOut 继承本模型,POST /projects 201
    # 响应恒默认 False(新建即置顶无意义,消费方勿依赖)
    is_pinned: bool = False


class ArtistAccountCreatedOut(BaseModel):
    """内嵌建号一次性回显(方案 D10):temporary_password 只在 POST /projects 201
    响应体回显,不落 audit / log(照 UserCreateOut「只回显一次」注释惯例)。"""

    user_id: uuid.UUID
    username: str
    name: str
    temporary_password: str


class ProjectCreatedOut(ProjectOut):
    """POST /projects 201 专用响应(方案 D10):与 GET 列表/详情的 ProjectOut 分离,
    artist_account 仅创建时填充;不带 artist_account 时序列化为恒 null 键(结构兼容、
    无功能影响;勿用 response_model_exclude_none —— 会连 description 等既有可空键
    一并剥掉,反而改变现状响应形状)。"""

    artist_account: ArtistAccountCreatedOut | None = None


# ─── 目录模板(2026-10-10,方案 §4.1)─────────────────────────────────────────
class FolderTemplateEntryIn(BaseModel):
    """目录模板条目入参:一条目录相对路径,如 `素材/视频/原始`(无前后 `/`)。

    结构 / 长度 / 深度校验在路由层 `_validate_entry_paths`(422 指明第几条、
    何因);strip 后的值才是校验与持久化对象(路由层负责,Pydantic 不归一化)。
    """

    path: str = Field(..., min_length=1, max_length=600)


class FolderTemplateIn(BaseModel):
    """POST /admin/folder-templates 入参;entries 1..200 条(空模板无意义,§11)。"""

    name: str = Field(..., min_length=1, max_length=128)
    description: str | None = Field(None, max_length=1024)
    entries: list[FolderTemplateEntryIn] = Field(..., min_length=1, max_length=200)


class FolderTemplateEntryOut(BaseModel):
    path: str


class FolderTemplateOut(BaseModel):
    """模板出参(列表项与单对象同形);带全量 entries 供 NewProjectModal 预览。"""

    id: uuid.UUID
    name: str
    description: str | None
    entry_count: int
    entries: list[FolderTemplateEntryOut]


# ─── assets ───────────────────────────────────────────────────────────────────
class AssetOut(ORMModel):
    id: uuid.UUID
    folder_id: uuid.UUID
    filename: str
    minio_bucket: str
    minio_key: str
    etag: str | None
    minio_version_id: str | None
    size_bytes: int
    content_type: str | None
    created_at: datetime
    # 软删时间;普通列表恒 None(已删的查不到),回收站列表有值
    deleted_at: datetime | None = None
    # B-4:worker 生成的缩略图 / 标签等 metadata;前端按需读
    tags: dict = {}
    # 标签 + 盲搜(#151):用户自由标签 + 备注
    user_labels: list[str] = []
    notes: str | None = None


class SearchResultOut(AssetOut):
    """跨 folder 盲搜结果 — AssetOut + 归属信息(前端导航 / 展示用)。"""

    folder_name: str
    project_id: uuid.UUID
    project_name: str


class AssetMetaUpdateIn(BaseModel):
    """打标 / 改标(#151)。

    user_labels / notes 缺省 = 不改该项;显式传空数组 / 空串 = 清空。
    labels_mode(方案 §1.1):replace(默认)= 整条替换,现行为完全不变;
    merge = 与 DB 现值取并集(DB 现值在前、新标签追加在后,顺序写死),
    并集仍过 50 条上限 —— 批量跨页打标用,未加载行的旧标签不被清掉。
    """

    user_labels: list[str] | None = None
    notes: str | None = None
    labels_mode: Literal["merge", "replace"] = "replace"


class AssetBatchPrefixIn(BaseModel):
    """批量文件名前缀(方案 §1.1)。

    prefix 校验:禁 "/"(前缀拼进 filename,路径分隔符会越出 folder 语义)、
    禁控制字符(Cc 类)、strip 后非空;服务端 NFC 归一,归一后复检 ≤128
    (归一可能合并码点,只查归一前长度会漏)。路由拿到的 prefix 已是
    归一后的值(「前缀比较两侧 NFC」的输入侧)。
    """

    asset_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=1000)
    action: Literal["add", "remove"]
    prefix: str = Field(..., min_length=1, max_length=128)

    @field_validator("prefix")
    @classmethod
    def _nfc_and_charset(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("prefix 不能为空白")
        if "/" in stripped:
            raise ValueError("prefix 不能包含路径分隔符 /")
        if any(unicodedata.category(ch) == "Cc" for ch in stripped):
            raise ValueError("prefix 不能包含控制字符")
        normalized = unicodedata.normalize("NFC", stripped)
        if len(normalized) > 128:
            raise ValueError("prefix NFC 归一后超长(>128)")
        return normalized


class AssetBatchMoveIn(BaseModel):
    """批量移动资产(W6 一期:项目内移动,方案 §6.2)。

    asset_ids ≤1000(batch-prefix 同上限);一期不收 cross_project 字段 ——
    跨项目是物理迁移(换 bucket),二期单独拍板,一期端点显式断言整批恰属
    一个项目且 target_folder 同项目(漏断言会把项目内端点变成事实跨项目入口)。
    """

    asset_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=1000)
    target_folder_id: uuid.UUID


class AssetBatchMoveSkipOut(BaseModel):
    """单资产跳过条目(reason 固定 ASCII 枚举,前端中文映射,batch-prefix 同款):
    duplicate_location = 已在目标夹;duplicate_filename = 目标夹已有同名未软删
    资产(决策 15,与百度导入 (folder_id, filename) 查重口径对齐,排除软删);
    deleted = 已软删或不存在(快照查不到)。"""

    asset_id: uuid.UUID
    reason: str


class AssetBatchMoveOut(BaseModel):
    """尽力而为 + 结果报告:对账恒等式 moved_count + len(skipped) + len(fga_pending)
    = 提交 asset_ids 去重后条数。fga_pending = DB 已迁入目标夹但 OpenFGA parent
    tuple 交换失败(重试后仍败,不 500 掩盖,方案 §6.2)。"""

    moved_count: int
    skipped: list[AssetBatchMoveSkipOut] = []
    fga_pending: list[uuid.UUID] = []


class TrashOut(BaseModel):
    """回收站列表 — items 为分页窗口(上限 500),total 为全量计数。

    total 独立返回:角标计数与「清空回收站」的规模提示不能被窗口截断误导。
    """

    items: list[AssetOut]
    total: int


class AssetListOut(BaseModel):
    """文件夹文件列表 — items 为分页窗口(默认 100,上限 500)+ total 全量计数。

    服务端分页:此前固定 limit=100 且前端不翻页,folder 超 100 后旧文件在
    列表里静默消失(数据仍在);total 独立返回让分页器展示真实规模。
    带 locate 查询参数时返回 locate_index = 目标在与列表同排序
    (created_at DESC, id DESC,未软删,本夹)下的 0 基全量序号;
    locate 缺省 / 目标不存在 / 已软删 / 他夹 → null(不区分原因)。
    """

    items: list[AssetOut]
    total: int
    locate_index: int | None = None


# ─── upload presigned ─────────────────────────────────────────────────────────
class UploadUrlRequest(BaseModel):
    folder_id: uuid.UUID
    filename: str = Field(..., min_length=1, max_length=512)
    content_type: str = "application/octet-stream"
    size_bytes: int = Field(..., ge=0)


class UploadMultipartCreateOut(BaseModel):
    upload_id: str
    key: str
    bucket: str


class UploadPartUrlOut(BaseModel):
    url: str
    expires_in: int


class UploadPartUrlItem(BaseModel):
    """批量签名单条(iOS 后台全量入队 §5.1):分片号 + 分片 PUT presigned URL。"""

    part_number: int
    url: str


class UploadPartUrlsOut(BaseModel):
    """批量签名响应(§5.1):start..start+count-1 逐片 URL + expires_in(秒)。"""

    urls: list[UploadPartUrlItem]
    expires_in: int


class UploadCompleteIn(BaseModel):
    upload_id: str
    # 必填:complete 按主键解析 folder。按 key 目录前缀反查在生产库会命中跨
    # project 的同名目录树(uq_folder_project_prefix 是 (project_id, prefix)
    # 维度,跨 project 同前缀合法)→ scalar_one_or_none 多行命中裸 500
    folder_id: uuid.UUID
    bucket: str
    key: str
    parts: list[dict[str, int | str]]


class UploadPartInfo(BaseModel):
    """multipart 单片信息(status 端点 open 态回传,iOS 后台对账 §5.3)。"""

    part_number: int
    size: int
    etag: str


class UploadStatusOut(BaseModel):
    """GET /uploads/{upload_id}/status 响应(会话对账三态,iOS 后台补完 §5.3)。

    open = multipart 仍在(parts 为已上传分片快照;expected_parts 按会话元数据
    ceil(size/16MB) 回填,旧会话无元数据 → null,客户端退化为按本地已知总片数判);
    completed = 资产已入库(asset 非空);gone = 会话已死且无资产(被 abort / 超期清走)。
    """

    state: Literal["open", "completed", "gone"]
    asset: AssetOut | None = None
    parts: list[UploadPartInfo] = []
    expected_parts: int | None = None


# ─── download link ────────────────────────────────────────────────────────────
class DownloadLinkOut(BaseModel):
    url: str
    expires_in: int
    is_sensitive: bool


# ─── approvals(iter6)────────────────────────────────────────────────────────
class ApprovalCreateIn(BaseModel):
    # #129: 加 folder 支持(model + permissions + approval_service 全链路接通)
    target_type: str = Field(..., pattern=r"^(sensitive_folder|asset|project|folder)$")
    target_id: uuid.UUID
    action: str = Field(..., pattern=r"^(download|access)$",
                        description="download=临时下载(grant_explicit_download);"
                                    "access=邀请进 sensitive_folder")
    duration_seconds: int | None = Field(None, ge=60, le=365 * 24 * 3600,
                                         description="None=永久(仅 action=access 时)")
    reason: str = Field(..., min_length=4, max_length=2000)


class ApprovalDecisionIn(BaseModel):
    decision_note: str | None = Field(None, max_length=2000)


# ─── folders(iter7)──────────────────────────────────────────────────────────
class FolderCreateIn(BaseModel):
    project_id: uuid.UUID
    parent_folder_id: uuid.UUID | None = None
    name: str = Field(..., min_length=1, max_length=255)
    is_sensitive: bool = False
    minio_prefix: str | None = Field(None, max_length=1024,
                                      description="未给则自动 = '<parent_prefix>/<name>/'")


class FolderOut(ORMModel):
    id: uuid.UUID
    project_id: uuid.UUID
    parent_folder_id: uuid.UUID | None
    name: str
    minio_prefix: str
    is_sensitive: bool
    created_at: datetime
    # 整棵子树(含本夹直接)活跃文件数(deleted_at IS NULL;软删不计)——
    # 仅 list_folders 端点回填,create/get 单条响应均为默认 0,单条消费方勿依赖
    # (folder-subtree-file-badge 方案 §3.1/§3.4;口径走 parent_folder_id 结构链,
    # 禁 minio_prefix 前缀匹配 §2)
    subtree_file_count: int = 0
    # 本夹直属(不含子树)活跃文件数(同 deleted_at IS NULL 口径)——与
    # subtree_file_count 同惯例:仅 list_folders 端点回填(direct GROUP BY 直出),
    # create/get 单条响应恒默认 0;用于 app/web 行内「N 项」显示(>0 才显示),
    # subtree_file_count 仅用于图标实心;直属=0 则行内不显示任何数字
    # (2026-10-22 app-polish-2 K1)
    direct_file_count: int = 0
    # 当前 user 对本 folder 的有效权限(派生 can_*)— get_folder 时填充
    my_can_view: bool = False
    my_can_download: bool = False
    my_can_upload: bool = False
    my_can_admin: bool = False
    # 组级「删除文件/文件夹」开关生效态(2026-10-16 F8)= is_org_file_deleter(当前
    # user)且 folder#can_view(**裸 FGA check,不含 public 浏览直通,决策 #9**,
    # 与四个删除守门的组开关分支同口径)且非 sensitive;**不含**系统管理员直通
    # (系统 admin 的删除入口由 my_can_admin 闸门表达,本字段只反映组开关授权)。
    # 仅 get_folder 端点回填(与 my_can_* 同惯例),列表/创建响应为默认 False
    my_delete_grant: bool = False


class FolderInviteIn(BaseModel):
    # subject 二选一 — 任选其一传(#154:department 轴写入下线,ADR-0007):
    user_id: uuid.UUID | None = None      # 单人 user(users.id UUID)
    group_id: str | None = None           # 本地用户组(groups.id UUID)
    # 邀请等级(v4 新增,旧调用方默认 viewer)
    level: str = Field("viewer", pattern=r"^(viewer|downloader)$")
    duration_seconds: int | None = Field(None, ge=60, le=365 * 24 * 3600,
                                         description="None=永久邀请;int=时间限定")


class FolderUpdateIn(BaseModel):
    """PATCH /folders/{id} 入参(W4/W5 目录改名 / 层级移动,需求 §3.5)。

    name 与 parent_folder_id 至少传一;「是否传了」由路由以 model_fields_set 判定
    (缺省 ≠ 显式 null):parent_folder_id **显式传 null** = 移为项目一级
    (前端目标集合含项目根);name 显式传 null 一律 422(不改名请省略字段)。
    """

    name: str | None = Field(None, min_length=1, max_length=255)
    parent_folder_id: uuid.UUID | None = Field(
        None, description="新父文件夹 id;显式 null = 移为项目一级",
    )


class FolderSearchResultOut(ORMModel):
    """GET /folders/search 单条命中(2026-12-10 PC 全局搜索方案 §5.2 第 4 条)。

    path_names / path_ids:自**一级文件夹**起至命中夹自身的名称 / id 正序链
    (如 ["2026拍摄", "精修"]),由路由层 WITH RECURSIVE 向上回溯构建;
    project_name 供全局搜索结果展示「项目 / 路径」面包屑。
    """

    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    parent_folder_id: uuid.UUID | None = None
    name: str
    is_sensitive: bool
    path_names: list[str]
    path_ids: list[uuid.UUID]
    direct_file_count: int = 0
    created_at: datetime
    updated_at: datetime


class ApprovalOut(ORMModel):
    id: uuid.UUID
    applicant_user_id: uuid.UUID
    target_type: str
    target_id: uuid.UUID
    action: str
    duration_seconds: int | None
    reason: str
    status: str
    feishu_instance_code: str | None
    approver_user_id: uuid.UUID | None
    decided_at: datetime | None
    decision_note: str | None
    created_at: datetime
    # #136/#137: router 层 enrich(approval row 无这俩列;反查 resolve_target_name)
    # target_name = 人类可读资源名;parent_project_id = folder/asset 时的父项目(导航用)
    target_name: str | None = None
    parent_project_id: uuid.UUID | None = None
    # 审批人视角:申请人姓名 + asset 目标所在 folder(审批行跳转/溯源用)
    requester_name: str | None = None
    folder_id: uuid.UUID | None = None


# ─── 本地账号密码登录(#149)──────────────────────────────────────────────
class LocalLoginIn(BaseModel):
    """账号密码登录;username 不强制邮箱格式(拼音 / 工号友好)。"""

    username: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=128)


class ChangePasswordIn(BaseModel):
    """修改密码:old_password 必填;new_password 走密码策略校验。"""

    old_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=1, max_length=128)


# ─── MCP 素材服务:个人访问令牌(PAT;方案 D2/D3,2026-10-30)───────────────────
class TokenCreateIn(BaseModel):
    """POST /api/v1/auth/tokens 入参。

    name 是用户自定义识别名(如「我的 ZCode」);expires_in_days 1~365、默认 90
    (D3;0 与 366 由 Pydantic 直接 422)。
    """

    name: str = Field(..., min_length=1, max_length=128)
    expires_in_days: int = Field(90, ge=1, le=365)


class TokenCreatedOut(BaseModel):
    """创建响应 —— **token 明文只在此回显一次**(响应带 Cache-Control: no-store)。

    此后任何列表/详情端点都不再返回明文,只有 token_prefix 供识别。
    """

    id: uuid.UUID
    name: str
    token: str
    token_prefix: str
    expires_at: datetime


class TokenOut(BaseModel):
    """GET /api/v1/auth/tokens 列表项(永不含明文 / token_hash)。

    expired 为响应期派生列(expires_at <= now),不落库;默认列表只回活跃行
    (未吊销未过期),`?include_revoked=1` 才含历史行并带 revoked_at/expired 标注。
    """

    id: uuid.UUID
    name: str
    token_prefix: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime
    revoked_at: datetime | None = None
    expired: bool = False


# ─── MCP 通道配置(方案 D5/D6;PUT /admin/mcp-settings 与读侧解析共用)───────────
class McpSettingsIn(BaseModel):
    """MCP 通道配置(绝对配额两级闸 + 前置 IP 桶,方案 D5/D6)。

    合法域与跨字段校验是 PUT 422 的唯一来源(admin 端点直接复用本模型):
    - max_concurrency 1~8(3 倍并发 <= DB 连接池 30;上调须同步评估 pool);
    - per_token_concurrency 1~8 且 <= max_concurrency(否则单令牌配额无意义);
    - per_token_rpm 1~450(上限由 2 倍 <= per_ip_rpm 900 反推);
    - per_ip_rpm 1~900(与边缘 limit_req 15r/s 对齐)且 >= 2 倍 per_token_rpm
      (保证同出口至少容纳 2 个单令牌 agent)。

    默认值 = 迁移 0020 的 seed 行,且**必须能通过本模型校验**(D6:管理员一开
    通道就处于合法默认态)。
    """

    enabled: bool = False
    max_concurrency: int = Field(8, ge=1, le=8)
    per_token_concurrency: int = Field(4, ge=1, le=8)
    per_token_rpm: int = Field(120, ge=1, le=450)
    per_ip_rpm: int = Field(600, ge=1, le=900)

    @model_validator(mode="after")
    def _cross_field(self) -> McpSettingsIn:
        if self.per_token_concurrency > self.max_concurrency:
            raise ValueError("per_token_concurrency 不能大于 max_concurrency")
        if self.per_ip_rpm < 2 * self.per_token_rpm:
            raise ValueError("per_ip_rpm 必须 >= 2 * per_token_rpm(同出口至少容纳 2 个单令牌 agent)")
        return self


# ─── 百度网盘备份(方案 §5.2,批次 1:binding + 网盘目录浏览)───────────────────
class BaiduBindingOut(BaseModel):
    """绑定状态;bound = status=='active'(expired/unbound 均提示重新绑定)。"""

    bound: bool
    status: str                       # active / expired / unbound
    expires_at: datetime | None = None
    # UI 显示绑定账号(§4:昵称缺失回退展示 uid);未绑定为 None
    baidu_uid: str | None = None
    nickname: str | None = None


class BaiduAuthorizeUrlOut(BaseModel):
    """oob 授权链接(用户在任意可上网设备浏览器打开,授权后复制授权码回填)。"""

    url: str


class BaiduBindIn(BaseModel):
    """授权码回填(10 分钟内单次有效;只换 token 不存 code)。"""

    code: str = Field(..., min_length=1, max_length=256, description="oob 授权码")


class BaiduBindOut(BaseModel):
    """绑定/重授权成功返回。"""

    bound: bool = True
    status: str = "active"
    expires_at: datetime
    baidu_uid: str
    nickname: str | None = None


class BaiduNetdiskFolderOut(BaseModel):
    """网盘目录树条目(目录 + 文件两态;文件行前端灰显不可选,保持「选目录建任务」语义)。

    目录:size_bytes=None,path 即完整路径(现状口径),name 从 path 末段派生;
    文件:size_bytes 恒有值(百度缺省按 0),path 由路由层按目录 + server_filename
    显式拼接(文件条目的 path 字段实测亦为完整路径,与枚举侧口径一致;拼接是
    为了显式自证、不依赖该字段口径)。
    """

    path: str
    name: str
    is_dir: bool = True
    size_bytes: int | None = None


class BaiduNetdiskFoldersOut(BaseModel):
    """网盘目录懒加载响应;truncated=True 时前端提示「目录过大,分批浏览」。"""

    list: list[BaiduNetdiskFolderOut]
    truncated: bool = False


class BaiduTaskCreateIn(BaseModel):
    """新建备份任务(§5.2):target_folder_id 不传 = 项目根(自动创建承接夹)。"""

    source_dir: str = Field(..., min_length=1, max_length=1024, description="网盘目录绝对路径")
    project_id: uuid.UUID
    target_folder_id: uuid.UUID | None = None
    # 创建同名文件夹开关:开启后导入落 目标文件夹/<网盘目录末段名>(仅显式目标夹
    # 生效);项目根模式(target_folder_id 不传)后端静默归一 false(F4)
    create_same_name_folder: bool = Field(
        False,
        description="开启后导入内容落 目标文件夹/<网盘目录末段名>;"
                    "target_folder_id 不传时后端静默归一 false(F4)",
    )


class BaiduTaskOut(BaseModel):
    """任务对象(§3.1/§5.2;queued/eta_seconds 等为接口派生,前端契约对齐 WP2)。"""

    id: uuid.UUID
    source_dir: str
    project_id: uuid.UUID
    project_name: str | None = None
    target_folder_id: uuid.UUID | None = None
    target_folder_name: str | None = None      # NULL = 目标夹已删除(UI 显示「(已删除)」)
    target_auto_created: bool = False
    # 创建同名文件夹开关(归一后的生效值):开启且显式目标夹时实际落点为
    # 目标夹/<末段名>(F2/F6);项目根模式恒 false,前端据此决定目标串后缀
    create_same_name_folder: bool = False
    # W1 创建时跨项目路径预警:目标前缀与其他项目文件夹重叠时回填对方项目名
    # (≤3,rtrim('/') 归一比较,不过滤归档/软删)。仅创建响应由 handler 后赋值
    # 回填,列表/详情侧不落库、保持默认(见 routers/baidu_backup.py create_task)。
    cross_project_prefix_overlap: bool = False
    overlap_project_names: list[str] | None = None
    status: str                                 # enumerating/running/completed/cancelled/failed
    queued: bool = False                        # 派生态派生:活动中但当前无 runner 实际推进
    fail_reason: str | None = None
    cancel_requested: bool = False
    total_files: int | None = None
    done_files: int | None = None
    failed_files: int | None = None
    skipped_files: int | None = None
    cancelled_files: int | None = None
    total_bytes: int | None = None
    done_bytes: int = 0
    speed_bps: int = 0
    eta_seconds: int | None = None              # speed_bps<=0 → None(「估算中」)
    retryable_failed_files: int | None = None   # failed 且 non_retryable=false 行数
    created_at: datetime
    updated_at: datetime


class BaiduTasksPage(BaseModel):
    """任务分页(ORDER BY created_at DESC, id DESC 稳定排序,§5.2)。"""

    items: list[BaiduTaskOut]
    total: int


class BaiduTaskFileOut(BaseModel):
    """manifest 行;target_path = 行级目录回退任务级目录 + rel_path 动态拼装(§5.2)。"""

    id: uuid.UUID
    fs_id: int
    source_path: str
    source_size: int
    rel_path: str
    target_path: str | None = None             # 皆 NULL = 目标已删除(UI 回退源路径+标注)
    status: str
    overwrite: bool = False
    bytes_done: int = 0
    attempts: int = 0
    last_error: str | None = None
    non_retryable: bool = False
    asset_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class BaiduTaskFilesPage(BaseModel):
    items: list[BaiduTaskFileOut]
    total: int


class BaiduCancelOut(BaseModel):
    """cancel 202 响应:finalized=true=API 已直接终态化,false=交 worker 消费(§5.2)。"""

    finalized: bool


class BaiduReviveOut(BaseModel):
    """复活型操作(retry-failed/单文件 retry/overwrite)202 响应。"""

    finalized: bool = True
    status: str                                 # 复活后的目标状态(enumerating/running)


# ─── admin directory 用户管理(2026-10-10 F3/F4/F5,B2 集中定义)────────────────
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_email_format(value: str | None) -> str | None:
    """email 轻量格式校验(D6:仅格式,不发验证邮件;不引 email-validator 新依赖)。

    None 放行(未填 / 显式清空);空白串视为未填归一成 None(兼容旧客户端
    email="" 的创建行为);其余须形如 local@domain.tld 的宽松格式。
    """
    if value is None:
        return None
    v = value.strip()
    if not v:
        return None
    if not _EMAIL_RE.fullmatch(v):
        raise ValueError("email 格式不正确")
    return v


def _validate_name_format(value: str | None) -> str | None:
    """name 轻量校验(契约「提供则须非空」,POST/PATCH 同口径)。

    None 放行(PATCH 未传 = 不改);strip 后为空(空串 / 全空白)→
    ValueError(422);其余返回去首尾空白后的值入库。
    """
    if value is None:
        return None
    v = value.strip()
    if not v:
        raise ValueError("name 不能为空 / 全空白")
    return v


class DirectoryUserOut(BaseModel):
    """admin 目录用户条目(列表分页项 / 编辑响应基类;不泄露 password_hash)。"""

    id: uuid.UUID
    username: str | None
    name: str
    email: str | None
    is_active: bool
    must_change_password: bool
    created_at: datetime
    resigned_at: datetime | None
    # W1:登录锁定状态,**只反映 user 维度**(IP 维度命中时登录照样 429 但不在此
    # 显示,前端 pill 文案需标注「用户名维度」);列表端点批量 pipeline MGET 三形态
    # 锁 key,详情/建号/编辑响应单查真实值;锁定状态以实时查 Redis 为准,不从审计推断
    login_locked: bool = False
    # 账号创建人姓名(user-delegation,2026-11-15):列表端点按 created_by 一次
    # join 批量回显(勿 N+1);NULL(无来源,如存量未回填/创建人被删)→ 前端显示「—」
    created_by_name: str | None = None
    # 账号创建人 id(member-claim,2026-12-07):管理员编辑弹窗回显/改创建人用;
    # 子类(DirectoryUserDetailOut / UserCreateOut)自动继承;None = 无源
    created_by: uuid.UUID | None = None
    # 绑定手机号(建号 username=大陆手机号自动绑定,2026-11-25):完整号回显给
    # 管理侧(编辑弹窗只读展示;列表/创建/PATCH 响应同字段,前端列表不展示)
    phone: str | None = None


class UserCreateIn(BaseModel):
    """POST /admin/directory/users 入参。

    username 建后即定(D7);email 轻格式校验(D6);group_ids=F3 建用户同时
    入组(默认 [],≤50 对齐权限模板上限 D9),组存在性在路由内先全量校验
    (任一无效 → 422,用户不创建,F3.3 原子)。
    """

    username: str = Field(..., min_length=2, max_length=64,
                          pattern=r"^[a-zA-Z0-9._-]+$",
                          description="登录名:拼音/工号友好,不强制邮箱格式")
    name: str = Field(..., min_length=1, max_length=128)
    email: str | None = Field(None, max_length=255)
    # ≤50 上限(D9)在路由层校验:契约要求超限 422 detail 含 invalid_group_ids,
    # Pydantic max_length 的校验错误文案不带该标识
    group_ids: list[uuid.UUID] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _name_format(cls, v: str | None) -> str | None:
        return _validate_name_format(v)

    @field_validator("email")
    @classmethod
    def _email_format(cls, v: str | None) -> str | None:
        return _validate_email_format(v)


class UserUpdateIn(BaseModel):
    """PATCH /admin/directory/users/{id} 入参(§3):全部可选,缺省=不改。

    name 提供则须非空;email 显式 null=清空(D6,路由以 model_fields_set
    区分「未传」与「传 null」);group_ids 全量同步终态(D3,以勾选集为准
    diff 加/移);username 不可改(D7 建后即定);created_by 仅系统管理员可改
    (member-claim §4.1.5:未传=不动完全向后兼容,显式 null → 422 拒绝清空,
    D5;非 admin 传了 → 403,路由强拦)。
    """

    name: str | None = Field(None, min_length=1, max_length=128)
    email: str | None = Field(None, max_length=255)
    # ≤50 上限(D9)同 UserCreateIn:路由层校验,422 带 invalid_group_ids 标识
    group_ids: list[uuid.UUID] | None = Field(None)
    # 创建人 tri-state(member-claim 方案 §4.1.5):None(未传)= 不动;显式传
    # 「是否传了」由路由以 model_fields_set 判定,与 email 同款
    created_by: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def _name_format(cls, v: str | None) -> str | None:
        return _validate_name_format(v)

    @field_validator("email")
    @classmethod
    def _email_format(cls, v: str | None) -> str | None:
        return _validate_email_format(v)


class DirectoryUserDetailOut(DirectoryUserOut):
    """§2 用户详情 = DirectoryUserOut + 所属组(group_names 与 group_ids 同序)。"""

    group_ids: list[uuid.UUID]
    group_names: list[str]


class DirectoryUsersPageOut(BaseModel):
    """§4 用户列表分页(D4 破坏性改版,前端同批改);total=同条件(q/is_active)count。"""

    items: list[DirectoryUserOut]
    total: int
    limit: int
    offset: int


# ─── 成员认领(2026-12-07 member-claim 方案 §4.1.4)────────────────────────────
class ClaimableUserItem(BaseModel):
    """认领搜索结果行;claim_status 是后端唯一真值(前端按三态渲染置灰/可点)。

    created_by_name 回显防窥探(D7):already_claimed → 回显;claimable → 仅
    调用方为系统 admin 时回显;ineligible → 一律 None(不暴露越权账号归属)。
    """

    id: uuid.UUID
    username: str | None
    name: str
    is_active: bool
    group_names: list[str]            # 所属组名称列表(按组名排序,便于组长识别)
    claim_status: ClaimStatus         # 后端唯一真值:可认领 / 无法认领 / 已被认领
    created_by_name: str | None = None


class ClaimableUsersOut(BaseModel):
    """GET /users/claimable 响应;total=同条件全量计数(前端提示「结果过多请
    精确关键词」),items 为前 limit 条窗口。"""

    items: list[ClaimableUserItem]
    total: int


# ─── 使用统计聚合(2026-10-27 usage-analytics,需求 §4)────────────────────────
# 各行 users 由 GROUPING SETS 对应分组集独立去重产出,跨组不可加(严禁行间求和
# 推导);排序契约在服务层单点实现,模型只定形状。
UsageMetric = Literal["active_users", "logins"]


class UsageTotalsRow(BaseModel):
    """全窗口总计(GROUPING SETS () 分组集独立产出)。"""

    users: int
    events: int


class UsagePlatformRow(BaseModel):
    platform: str          # android_app/ios_app/app_legacy/web_desktop/web_mobile/unknown
    users: int
    events: int


class UsagePlatformClassRow(BaseModel):
    platform_class: str    # web(= web_desktop+web_mobile 合并去重)/android_app/ios_app/app_legacy/unknown
    users: int
    events: int


class UsageNetworkRow(BaseModel):
    network: str           # lan/wan/unknown
    users: int
    events: int


class UsageCrossRow(BaseModel):
    """(platform, network) 交叉行;users 为该组合内去重,与 by_platform 行不可互推。"""

    platform: str
    network: str
    users: int
    events: int


class UsageDailyRow(BaseModel):
    """(date, platform, network) 完整三元组日行(无日粒度部分合计);date=Asia/Shanghai 日界。

    daily 的 users 跨行不可加(同日跨维度求和会重复计数),events 可加。
    """

    date: str
    platform: str
    network: str
    users: int
    events: int


class UsageStatsOut(BaseModel):
    """GET /api/v1/admin/usage/stats 响应(需求 §4)。

    from/to 响应键为 SQL/JSON 常用字 `from`(`to`),Python 侧用 from_/to_time
    + Field alias 承载;FastAPI 响应序列化默认 by_alias=True,线上键名正确。
    """

    metric: UsageMetric
    from_time: datetime = Field(..., alias="from")
    to_time: datetime = Field(..., alias="to")
    totals: UsageTotalsRow
    by_platform: list[UsagePlatformRow] = []
    by_platform_class: list[UsagePlatformClassRow] = []
    by_network: list[UsageNetworkRow] = []
    cross: list[UsageCrossRow] = []
    daily: list[UsageDailyRow] = []


# ─── 登录风控(2026-10-28 risk-control-module-plan §3.1)──────────────────────
RiskMatchKind = Literal["unique", "none", "ambiguous"]


class RiskMatchedUser(BaseModel):
    """锁的登录名形态(form)反查命中的账号条目。

    username 可空:老飞书用户无本地登录名(tables.py username 列 nullable),
    name 形态锁命中这类用户时为 None —— 声明成 str 会让整个端点
    ValidationError 500(§3.1 ⚠)。
    """

    id: uuid.UUID
    username: str | None
    name: str


class RiskUserLock(BaseModel):
    """被锁的登录名形态行;form = 锁 key 的登录名形态(小写)。

    match 口径与登录三级匹配同构但**刻意保守**:批量 OR 单查询下
    「form 命中 A.username 又命中 B.name」判 ambiguous(登录分层短路语义下
    是 unique),歧义展示不给解锁入口,防误伤重名用户(§3.1 已知偏差,非 bug)。
    matched_users:unique = 1 条;ambiguous = 全部命中;none = []。
    """

    form: str
    match: RiskMatchKind
    matched_users: list[RiskMatchedUser] = []
    # 当前窗口失败计数(滚动窗口,每次失败刷新 TTL,非累计)
    fail_count: int
    # 锁剩余秒数(PTTL 毫秒上取整)
    lock_ttl_seconds: int


class RiskIpLock(BaseModel):
    """被锁 IP 行。

    ip 可能是哨兵 ``unknown``(login 链路 request_ip 缺失回落值,如实展示,
    「未知 IP(链路异常,IP 缺失)」标注由前端渲染;后端不做静默过滤)。
    recent_failed_userforms = 近 24h 该 IP 的 local_login_failed 审计反查
    用户名去重集(lower 口径,与 W1 解锁连带清一致)。
    """

    ip: str
    fail_count: int
    lock_ttl_seconds: int
    recent_failed_userforms: list[str] = []


class RiskLocksOut(BaseModel):
    """GET /api/v1/admin/risk/locks 响应;users / ips 均按 lock_ttl_seconds
    降序(新触发的在前),两列表为空 = 当前无任何锁。"""

    users: list[RiskUserLock] = []
    ips: list[RiskIpLock] = []


class RiskIpUnlockOut(BaseModel):
    """POST /api/v1/admin/risk/locks/ips/{ip}/unlock 响应。

    was_locked 严格语义 = 锁 key 曾存在(先 ip_lock_exists 预判再清除;
    残留失败计数被清不算锁过)。
    """

    ip: str
    was_locked: bool


# ─── 文件上传数量统计(2026-11-06 stats-panel-upload-stats,需求 §4.1)──────────
# 四桶互斥由服务层单条 CASE 保证(优先级 livp > 口播视频 > 生活视频 > 图片,每条
# 资产恰好落一桶),故 total = 四桶之和 ≡ count(*);summary = rows 逐列求和
# (排序与求和契约在服务层单点实现,模型只定形状,同 UsageStatsOut 惯例)。
class UploadStatsTotalsOut(BaseModel):
    """四分类计数(life_images=生活图文:图片+livp / voice_videos=口播视频 /
    life_videos=生活视频 / others=三者之外)+ total 合计。"""

    life_images: int
    voice_videos: int
    life_videos: int
    others: int
    total: int


class UploadStatsRowOut(UploadStatsTotalsOut):
    """按项目分行走分类计数;窗口内无资产的项目零填充全 0 行(表格诚实显示)。

    行集合 = 项目宇宙(GET /projects 同口径,零填充)∪ 计数面补充(仅 folder
    级 grant、项目不可见但有数即现,不零填充),语义差异见方案 §4.4。
    """

    project_id: uuid.UUID
    project_code: str
    project_name: str


class UploadStatsOut(BaseModel):
    """GET /api/v1/admin/stats/uploads 响应(需求 §4.1 契约)。

    rows 恒为数组(排序 total desc → project_name asc,宇宙为空时为 [],
    无 sentinel);summary = rows 逐列求和(后端为准,前端 Table Summary 同显)。
    """

    rows: list[UploadStatsRowOut] = []
    summary: UploadStatsTotalsOut


# ─── 用户级偏好(GET/PUT /api/v1/me/preferences;2026-11-19 设置页收拢包)──────
class PreferenceUpdateIn(BaseModel):
    """PUT /api/v1/me/preferences 入参 —— **部分更新语义**。

    None 字段跳过(不覆盖已存值);未知键照 pydantic 默认忽略。加新偏好键时
    在此补字段(None 默认)+ ``PreferencesOut`` 补字段 + 路由模块
    ``DEFAULT_PREFS`` 补默认值,端点与合并逻辑零改动。
    """

    folder_tree_default_collapsed: bool | None = None


class PreferencesOut(BaseModel):
    """GET/PUT /api/v1/me/preferences 响应 —— 永远返回已知键全集。

    缺省补默认值(无偏好行用户全 false,F11);PUT 返回合并后的全集,
    Web/App 双端读同一份。
    """

    folder_tree_default_collapsed: bool = False


# ─── 项目订阅(/api/v1/subscriptions;2026-12-03 订阅上传提醒)─────────────────
# 通知方式全集(channels;进一步联动校验在 router 层:wecom ⇄ wecom_webhook)
SubscriptionChannel = Literal["app", "wecom"]


class SubscriptionOut(ORMModel):
    """GET / POST / PATCH /api/v1/subscriptions 响应(§5 契约)。

    project_name / project_code 由 router JOIN projects 回填(订阅行本身
    不冗余项目元数据);channels 恒非空(建/改侧已校验)。
    """

    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str
    project_code: str
    channels: list[str]
    wecom_webhook: str | None = None
    created_at: datetime
    updated_at: datetime


class SubscriptionCreateIn(BaseModel):
    """POST /api/v1/subscriptions 入参 —— 批量订阅 1..50 个项目(F2/D8)。

    channels 非空、⊆ {app, wecom} 且与 wecom_webhook 的联动校验在 router 层
    (422 裸 HTTPException 文案,§5;Literal 层不拦是给 PATCH 合并语义留路)。
    """

    project_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    channels: list[str] = Field(min_length=1, max_length=2)
    wecom_webhook: str | None = None


class SubscriptionUpdateIn(BaseModel):
    """PATCH /api/v1/subscriptions/{id} 入参 —— **部分更新语义**(F4)。

    不可改项目(改项目=删了重订,方案 §5);channels 与 wecom_webhook
    至少一项(fields_set 判定,None 是可表达的显式清空值);联动校验在
    router 层按「实际提供的字段」合并库内值后做(§8 测试 4:去掉 wecom
    后库内 webhook 保留,不按 POST 全量口径误拦)。
    """

    channels: list[str] | None = None
    wecom_webhook: str | None = None


# ─── 推送设备 token(/api/v1/devices;2026-12-04 iOS APNs 系统推送)────────────
PushPlatform = Literal["ios"]


class PushTokenIn(BaseModel):
    """POST / DELETE /api/v1/devices/push-token 入参 —— 上报 / 注销 device token。

    platform 本期仅 'ios'(Literal 层直接拦,422);token 1..256 与
    push_device_tokens.token 列宽同口径(APNs hex 实际 128 字符,宽松留
    厂商格式余量)。
    """

    platform: PushPlatform
    token: str = Field(min_length=1, max_length=256)
