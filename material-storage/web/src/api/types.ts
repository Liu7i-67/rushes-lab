/** ms-api Pydantic schemas 镜像(只挑前端用到的字段)。*/

export interface Me {
  id: string;
  open_id: string | null;
  union_id: string | null;
  name: string;
  email: string | null;
  organization_id: string | null;
  is_active: boolean;
  is_system_admin: boolean;
  // PR-2: 可新建项目(口径 = is_org_admin ∨ 用户组 project_creator,含系统 admin)。
  // 可选 —— 旧后端无此字段,消费侧用 `?? is_system_admin` 回落。
  is_project_creator?: boolean;
  // 项目逻辑删除(§10):可删除项目(口径 = is_org_admin ∨ 用户组 project_deleter,含系统 admin)。
  // 可选 —— 旧后端无此字段,消费侧用 `?? is_system_admin` 回落。
  is_project_deleter?: boolean;
  // 目录模板(方案 §3.3):可管理目录模板(口径 = is_org_admin ∨ 用户组 folder_template_manager,
  // 含系统 admin)。可选 —— 旧后端无此字段,消费侧用 `?? is_system_admin` 回落。
  is_folder_template_manager?: boolean;
  // 艺人账号内嵌(方案 §4.4):新建项目弹窗「艺人账号」区闸门(口径 = is_org_admin ∨
  // 用户组 artist_account_creator,含系统 admin)。可选 —— 旧后端无此字段,消费侧用
  // `?? is_system_admin` 回落(照 is_project_creator 惯例)。
  is_artist_account_creator?: boolean;
  // 删除文件/文件夹权限可授予用户组(2026-10-16):可删除文件与文件夹(口径 =
  // is_system_admin ∨ 用户组 file_deleter,不含 org admin 直通)。可选 —— 旧后端无
  // 此字段,消费侧用 `?? false` 回落(与 is_project_* 不同:旧后端本就无组级删除
  // 授权能力,回落 false 而非 is_system_admin;当前删除闸门实际走 Folder.my_delete_grant)。
  is_file_deleter?: boolean;
  // 重复文件清理(2026-12-24 方案 §5.3):可在项目详情页工具栏检测与清理项目重复文件
  // (口径 = is_system_admin ∨ 用户组 duplicate_cleaner)。可选 —— 旧后端无此字段,
  // 消费侧用 `?? is_system_admin` 回落(检测/清理端点守门本就含 admin 直通)。
  is_duplicate_cleaner?: boolean;
  // 统计面板(2026-11-06 方案 §3.2):可见「统计」入口(口径 = is_org_admin ∨
  // 用户组 stats_viewer,含系统 admin)。可选 —— 旧后端无此字段,消费侧用
  // `?? is_system_admin` 回落(照 is_folder_template_manager 惯例)。
  is_stats_viewer?: boolean;
  // 统计面板子模块「使用统计」(2026-11-06 方案 §3.2;口径 = is_org_admin ∨
  // 用户组 usage_stats_viewer ∧ stats_viewer,含系统 admin)。可选 —— 旧后端无
  // 此字段,消费侧用 `?? is_system_admin` 回落。
  is_usage_stats_viewer?: boolean;
  // 统计面板子模块「文件上传数量统计」(2026-11-06 方案 §3.2;口径 = is_org_admin ∨
  // 用户组 upload_stats_viewer ∧ stats_viewer,含系统 admin)。可选 —— 旧后端无
  // 此字段,消费侧用 `?? is_system_admin` 回落。
  is_upload_stats_viewer?: boolean;
  // 用户模块组级授权开放(2026-11-15 方案 §5.4):可见/可用「用户」模块(口径 =
  // is_org_admin ∨ 被组授权(user_create_grants 授权组成员),含系统 admin)。
  // 可选 —— 旧后端无此字段,消费侧用 `?? is_system_admin` 回落(照
  // is_folder_template_manager 三态门先例)。
  is_user_manager?: boolean;
  // 用户模块组级授权开放(2026-11-15 方案 §5.4):非 admin 被授权时 = 新建用户可选的
  // 目标组集合(含名称);admin 恒 [](admin 走 directory groups 接口取全量选项)。
  // 可选 —— 旧后端无此字段,消费侧用 `?? []` 回落。
  user_create_groups?: { id: string; name: string }[];
  // #149: 本地密码已设置(可走账号密码登录 / 修改密码)
  password_set: boolean;
  // #149: 首次登录强制改密(仅 password_set=true 时后端才报 true)
  must_change_password: boolean;
  // 百度网盘备份(方案 §5.2):功能开关,控制用户菜单入口显隐
  baidu_backup_enabled: boolean;
  // 手机号绑定/换绑 + 短信找回密码(2026-11-20 方案 §4):唯一绑定手机号(完整号,
  // D13;未绑定为 null)。可选 —— 旧后端无此字段,消费侧用 `?? null` 回落
  // (照 is_project_creator 惯例,SPA 先于 API 上线不炸)。
  phone?: string | null;
}

export interface AdminBrief {
  user_id: string;   // users.id UUID(#148 起,不再用飞书 open_id)
  name: string;
}

// ─── directory(#150 本地用户/组 CRUD)───────────────────────────────────────
export interface DirectoryUser {
  id: string;
  username: string | null;
  name: string;
  email: string | null;
  is_active: boolean;
  must_change_password: boolean;
  created_at: string;
  resigned_at: string | null;
  // W1(2026-10-17):登录锁定态 —— 列表端点批量 MGET 三形态 username/email/name 的
  // Redis user 锁 key,**只反映 user 维度**(IP 维度命中时此处不置位,登录仍会 429)。
  // 「解锁」行按钮与「登录已锁定」pill 依此渲染。可选 —— 旧后端无此字段,消费侧
  // falsy 回落(不渲染解锁入口,同 is_project_creator 惯例)。
  login_locked?: boolean;
  // 用户模块组级授权开放(2026-11-15 方案 §5.3):账号创建人姓名(users.created_by
  // 反查 join,列表批量回填非 N+1;存量无审计来源 / 创建人已删 → null,UI 显示「—」)。
  // 可选 —— 旧后端无此字段,消费侧 `?? '—'` 回落。DirectoryUserDetail 继承同名字段。
  created_by_name?: string | null;
  // 绑定手机号(建号 username=大陆手机号自动绑定,2026-11-25):完整号回显,
  // 编辑弹窗只读展示;列表/创建响应同字段但列表 UI 不展示。
  // 可选 —— 旧后端无此字段,消费侧 falsy 回落(未绑显示「—」)。
  phone?: string | null;
  // 成员认领 + 管理员改创建人(2026-12-07 方案 §4.1.5):账号创建人 users.id UUID。
  // 可选 —— 旧后端无此字段,消费侧 falsy 回落;管理员编辑弹窗回显/提交用。
  created_by?: string | null;
}

export interface DirectoryUserCreateOut extends DirectoryUser {
  temporary_password: string;
}

// §4:用户列表分页返回(total = 同 q/is_active 条件 count;破坏性变更,D4)
export interface DirectoryUsersPage {
  items: DirectoryUser[];
  total: number;
  limit: number;
  offset: number;
}

// §2:用户详情(编辑弹窗回显;group_names 与 group_ids 同序)
export interface DirectoryUserDetail extends DirectoryUser {
  group_ids: string[];
  group_names: string[];
}

// §3:PATCH 用户(全部可选键,缺省=不改;email 显式 null = 清空;group_ids 全量同步终态)
export interface DirectoryUserUpdateIn {
  name?: string;
  email?: string | null;
  group_ids?: string[];
  // 成员认领 + 管理员改创建人(2026-12-07 方案 §4.1.5):仅系统管理员可改(非管理员
  // 携带后端一律 403);前端仅在「实际变更」时携带,未改不传(避免原创建人为 null /
  // 已停用时重提交原值被后端校验误拦,D5)。
  created_by?: string;
}

// ─── 成员认领(2026-12-07 方案 §4.1.4;GET /api/v1/admin/directory/users/claimable)──
/** 认领判定态(后端唯一真值):claimable = 可认领 / ineligible = 规则 1 拦截(组越权 /
 *  系统管理员 / 本人 / 无组·无源,D1/D2)/ already_claimed = 创建人非白名单来源(已被认领)。 */
export type ClaimStatus = 'claimable' | 'ineligible' | 'already_claimed';

/** 认领搜索结果行(镜像后端 ClaimableUserItem;ineligible 时后端不回显 created_by_name,
 *  防组长窥探越权账号归属,D7 —— 前端也只显示「你无法认领该成员」)。 */
export interface ClaimableUserItem {
  id: string;
  username: string | null;
  name: string;
  is_active: boolean;
  group_names: string[];         // 所属组名称列表(按组名排序,便于组长识别)
  claim_status: ClaimStatus;
  created_by_name: string | null;
}

/** GET /users/claimable 响应(total = 匹配总数,前端用于「仅展示前 N 条」轻提示)。 */
export interface ClaimableUsersOut {
  items: ClaimableUserItem[];
  total: number;
}

export interface DirectoryGroup {
  id: string;
  name: string;
  description: string | null;
  member_count: number;
  created_at: string;
  // PR-2: 组级「新建项目」权限回显(新后端定向 read OpenFGA tuple;旧后端无此字段 → undefined 视为 false)
  can_create_project?: boolean;
  // §5: 组级「删除项目」权限回显(仿 can_create_project;旧后端无此字段 → undefined 视为 false)
  can_delete_project?: boolean;
  // 目录模板(方案 §4.3):组级「管理目录模板」权限回显(仿 can_create_project;旧后端无此字段 → undefined 视为 false)
  can_manage_folder_templates?: boolean;
  // 艺人账号(方案 §4.3):组级「新建项目时创建艺人账号」权限回显(仿 can_create_project;旧后端无此字段 → undefined 视为 false)
  can_create_artist_account?: boolean;
  // 删除文件/文件夹权限可授予用户组(2026-10-16):组级「删除文件与文件夹」权限回显
  // (仿 can_delete_project,真实态存 OpenFGA file_deleter tuple;旧后端无此字段 → undefined 视为 false)
  can_delete_files?: boolean;
  // 重复文件清理(2026-12-24 方案 §5.4):组级「检测与清理重复文件」权限回显
  // (仿 can_delete_files,真实态存 OpenFGA duplicate_cleaner tuple;旧后端无此字段 → undefined 视为 false)
  can_clean_duplicates?: boolean;
  // 统计面板(2026-11-06 方案 §3.3):组级「查看统计面板」父权限回显
  // (真实态存 OpenFGA stats_viewer tuple;旧后端无此字段 → undefined 视为 false)
  can_view_stats?: boolean;
  // 统计面板子模块:组级「使用统计」权限回显(仿 can_view_stats;旧后端无此字段 → undefined 视为 false)
  can_view_usage_stats?: boolean;
  // 统计面板子模块:组级「文件上传数量统计」权限回显(仿 can_view_stats;旧后端无此字段 → undefined 视为 false)
  can_view_upload_stats?: boolean;
  // 用户模块组级授权开放(2026-11-15 方案 §5.2):本组被授权使用用户模块时,成员新建
  // 用户可加入的目标组(id 与 names 同序,按组名排序;空数组 = 未授权,授权态 = 集合
  // 非空)。可选 —— 旧后端无此字段,消费侧 `?? []` 回落。
  user_create_group_ids?: string[];
  user_create_group_names?: string[];
}

export interface DirectoryGroupMember {
  user_id: string;
  username: string | null;
  name: string;
  email: string | null;
  is_active: boolean;
}

export interface Project {
  id: string;
  code: string;
  name: string;
  description: string | null;
  organization_id: string;
  minio_bucket: string;
  visibility: 'public' | 'private' | 'stealth';
  is_archived: boolean;
  created_at: string;
  admins: AdminBrief[];
  my_roles: ('admin' | 'uploader' | 'downloader' | 'viewer')[];
  // 项目置顶(方案 §2.4):当前用户是否已置顶(user 私有偏好;列表与详情两处回填,
  // 排序为后端「置顶优先 + created_at desc」)。可选 —— 旧后端无此字段,消费侧
  // 用 `!!p.is_pinned` 回落(缺省 false 同 ProjectCreatedOut 语义)。
  is_pinned?: boolean;
}

// ─── 艺人账号内嵌(方案 §4.1:POST /api/v1/projects 扩展)──────────────────────
/** 内嵌开通艺人账号入参(镜像 ArtistAccountIn;字段约束与 UserCreateIn 同款,服务端复检)。*/
export interface ArtistAccount {
  username: string;
  name: string;
}

/** 一次性回显的艺人账号创建结果(照 UserCreateOut「只回显一次」语义;不落 audit/log)。*/
export interface ArtistAccountCreated {
  user_id: string;
  username: string;
  name: string;
  temporary_password: string;
}

/** POST /projects 创建响应 = Project + artist_account(GET 列表/详情仍为 Project,不带该字段)。*/
export interface ProjectCreated extends Project {
  // 不带 artist_account 提交时后端序列化为 null(结构兼容键)
  artist_account?: ArtistAccountCreated | null;
}

/** POST /api/v1/projects 请求体(原 useCreateProject 内匿名内联类型,本次提名导出)。*/
export interface CreateProjectBody {
  code: string;
  name: string;
  description?: string;
  organization_id?: string;
  minio_bucket: string;
  admin_user_id: string;   // 必填:指派项目 admin(可以是自己;users.id UUID)
  initial_grants?: GrantEntry[];   // 可选:创建时同时授权(方案 §3;不传/空 = 现行为)
  folder_template_id?: string;     // 目录模板(方案 §4.2):可选;不选不传 = 与现状一致
  // 艺人账号内嵌(方案 §4.1):可选;不传 = 纯项目创建(现状行为)
  artist_account?: ArtistAccount;
}

// ─── 项目逻辑删除(§7:GET /api/v1/projects/deleted)──────────────────────────
/** 已删除项目条目(深隐藏+可恢复;deleted_by_name 为后端解析的操作人姓名)。*/
export interface DeletedProject {
  id: string;
  code: string;
  name: string;
  description: string | null;
  visibility: Project['visibility'];
  deleted_at: string;
  deleted_by: string | null;
  deleted_by_name: string | null;
}

/** 已删除项目分页窗口。*/
export interface DeletedProjectsPage {
  items: DeletedProject[];
  total: number;
  limit: number;
  offset: number;
}

// ─── 项目角色 / initial_grants(方案 §3:创建时直通授权)─────────────────────
export type ProjectRole = 'admin' | 'uploader' | 'downloader' | 'viewer';

/** initial_grants / 权限模板 items 共用的授权条目(kind + id + roles)。*/
export interface GrantEntry {
  kind: 'user' | 'group';
  id: string;            // user: users.id UUID(active) / group: groups.id UUID
  roles: ProjectRole[];
}

// ─── 项目权限模板(方案 §4;require_system_admin)────────────────────────────
export interface GrantTemplateItem extends GrantEntry {
  name: string;          // 解析后的主体名(主体已删/未命中走短 id 兜底)
  missing: boolean;      // true = 主体已删(预填后提交会被建项目存在性校验 400 拦下)
}

export interface GrantTemplate {
  id: string;
  name: string;
  description: string | null;
  is_default: boolean;
  items: GrantTemplateItem[];
}

// ─── 目录模板(方案 §4.1;/api/v1/admin/folder-templates)─────────────────────
/** 目录模板条目:项目根下的相对路径(如 `素材/视频/原始`;无前后 `/`)。*/
export interface FolderTemplateEntry {
  path: string;
}

/** 目录模板(列表项与 POST/PATCH 返回同形;entries 全量返回供树预览)。*/
export interface FolderTemplate {
  id: string;
  name: string;
  description: string | null;
  entry_count: number;
  entries: FolderTemplateEntry[];
}

// ─── GET /api/v1/users(PR-2 起弱门放宽至 project creator)────────────────────
/** /users 精简条目(镜像 users.UserBrief;只回 active 用户,停用走短 id 兜底)。*/
export interface UserBrief {
  id: string;
  username: string | null;
  open_id: string | null;
  union_id: string | null;
  name: string;
  email: string | null;
}

// ─── 默认模板直通 / 刷新默认权限(PR-3)─────────────────────────────────────
/** apply-default 单项目结果:成功项有 applied / skipped_stale,失败项只有 error(两种形状勿混用)。*/
export interface ApplyDefaultProjectResult {
  project_id: string;
  applied?: number;        // 实际补写的授权条目数(read 差集后,幂等跳过不计)
  skipped_stale?: number;  // 默认模板中主体已删/停用而跳过的条目数
  error?: string;          // 仅失败项有(部分成功语义:单项目失败不阻塞其余)
}

/** POST /api/v1/admin/grant-templates/apply-default 响应。*/
export interface ApplyDefaultResult {
  results: ApplyDefaultProjectResult[];
  total_applied: number;
  total_skipped: number;
}

export interface Folder {
  id: string;
  project_id: string;
  parent_folder_id: string | null;
  name: string;
  minio_prefix: string;
  is_sensitive: boolean;
  created_at: string;
  my_can_view?: boolean;
  my_can_download?: boolean;
  my_can_upload?: boolean;
  my_can_admin?: boolean;
  // 删除文件/文件夹权限可授予用户组(2026-10-16):组织级 file_deleter 开关对当前用户
  // 生效态(口径 = is_org_file_deleter ∧ folder#can_view ∧ 非 sensitive,不含系统
  // admin 直通)。删除文件/删除文件夹/回收站闸门用它与 my_can_admin 取或;可选 ——
  // 旧后端无此字段,消费侧用 `?? false` 回落。
  my_delete_grant?: boolean;
  // 子树活跃文件计数(整棵子树含本夹直接,deleted_at IS NULL):仅 GET /folders 列表端点
  // 回填,create/get 单条响应恒 0。>0 → 侧栏文件夹图标实心。可选 —— 旧后端无此字段,
  // 消费侧用 `?? 0` 回落。
  subtree_file_count?: number;
  // 直属活跃文件计数(不含子树):仅 GET /folders 列表端点回填,create/get 单条响应
  // 恒 0。2026-10-22 文件夹计数两端统一:>0 才在行内显示「N 项」;=0 不显示任何
  // 数字(即使子树有文件)。可选 —— 旧后端无此字段,消费侧用 `?? 0` 回落。
  direct_file_count?: number;
}

// ─── W4/W5:目录改名 / 移动(六项优化 2026-10-17;PATCH /api/v1/folders/{id})──
/** PATCH /folders/{id} 请求体(至少传一项;改名与移动同端点,前端拆两个入口)。
 *  parent_folder_id 显式 null = 移为项目一级(项目根);sensitive 源禁移动(后端 enforce)。*/
export interface FolderUpdateIn {
  name?: string;
  parent_folder_id?: string | null;
}

export interface Asset {
  id: string;
  folder_id: string;
  filename: string;
  minio_bucket: string;
  minio_key: string;
  etag: string | null;
  minio_version_id: string | null;
  size_bytes: number;
  content_type: string | null;
  created_at: string;
  // 软删时间;普通列表恒 null,回收站列表有值
  deleted_at?: string | null;
  // #151: 手工标签 + 备注(盲搜素材)
  user_labels: string[];
  notes: string | null;
  tags?: {
    thumbnail_key?: string;
    thumbnail_width?: number;
    thumbnail_height?: number;
    thumbnail_failed?: string;
    // livp 实况短片(ffmpeg 转码的 H.264);预览走 live-preview-url 签名
    live_video_key?: string;
    [k: string]: unknown;
  };
}

/** #151 盲搜结果 = Asset + 所在 folder / project 上下文(跨 folder 展示用)。*/
export interface SearchResult extends Asset {
  folder_name: string;
  project_id: string;
  project_name: string;
}

/** GET /api/v1/folders/search 结果行(PC 网盘化重构 §5.2/§5.4 第 11 条;镜像后端
 *  FolderSearchResultOut):文件夹名 pg_trgm 命中 + 完整路径面包屑(向上递归 CTE
 *  回溯,path_names[0] 为一级文件夹) + 直属活跃文件计数。后端已按 can_view 过滤,
 *  且对「敏感夹祖先链不可见」的历史孤儿条目整条剔除(零泄露)。 */
export interface FolderSearchResult {
  id: string;
  project_id: string;
  project_name: string;
  parent_folder_id: string | null;
  name: string;
  is_sensitive: boolean;
  /** 从一级文件夹到自身的名称链,如 ["2026拍摄", "精修"](与 path_ids 一一对应)。 */
  path_names: string[];
  path_ids: string[];
  direct_file_count: number;
  created_at: string;
  updated_at: string;
}

/** 回收站列表 = items 分页窗口(上限 500)+ total 全量计数(角标/清空提示用)。*/
export interface TrashAssets {
  items: Asset[];
  total: number;
}

// ─── 批量文件名前缀(PR-1:POST /api/v1/assets/batch-prefix)────────────────
export type BatchPrefixAction = 'add' | 'remove';

/** 批量改名结果(尽力而为 + 对账:renamed + skipped 恒等于提交的 asset_ids 数)。*/
export interface AssetBatchPrefixResult {
  renamed: number;
  skipped: number;
  // 键固定 ASCII,前端做中文映射(见 BatchPrefixModal)
  skipped_reasons: {
    too_long: number;         // add:加前缀后超长
    no_match: number;         // remove:不以该前缀开头
    already_prefixed: number; // add:已带该前缀
    empty_result: number;     // remove:剥离后为空串
    deleted: number;          // 已删除/不存在
  };
}

// ─── W6 一期:文件批量移动(六项优化 2026-10-17;POST /api/v1/assets/batch-move)──
/** 单条跳过明细(reason 键固定 ASCII:duplicate_location / duplicate_filename,前端中文映射)。*/
export interface AssetBatchMoveSkipped {
  asset_id: string;
  reason: string;
}

/** 批量移动结果(对账恒等式:moved_count + skipped 条数 + fga_pending 条数 = 提交数)。
 *  fga_pending = DB 已移动但 FGA parent tuple 交换失败的资产 id(后台幂等巡检兜底,
 *  页面明示「权限同步延迟」;HTTP 恒 200,不以 500 掩盖)。*/
export interface AssetBatchMoveResult {
  moved_count: number;
  skipped: AssetBatchMoveSkipped[];
  fga_pending: string[];
}

/** 文件夹文件列表 = items 分页窗口(服务端分页)+ total 全量计数(分页器用)。*/
export interface AssetList {
  items: Asset[];
  total: number;
  // 盲搜跳转定位(方案 §2.1):locate 目标在与列表同排序(created_at DESC, id DESC)
  // 下的 0 基全量序号,不受 limit/offset 窗口影响。locate 缺省 / 目标不存在、已软删、
  // 他夹 → null(不区分原因)。可选 —— 旧后端无此键,消费侧按「键存在且为 number」
  // 判读(FolderDetailPage 失败守卫②,兼容混合部署窗口)。
  locate_index?: number | null;
}

// ─── 项目重复文件检测与清理(2026-12-24 方案 §5.6;POST /api/v1/projects/{id}/duplicates/*)──
/** 重复组内单文件明细(镜像后端 DuplicateAssetItem;uuid/datetime 均为 ISO 字符串)。*/
export interface DuplicateAssetItem {
  id: string;
  folder_id: string;
  folder_path: string;
  filename: string;
  size_bytes: number;
  content_type: string | null;
  created_at: string;
  user_labels: string[];
  notes: string | null;
  is_sensitive: boolean;
}

/** 单个重复组(keep 恒为组内 created_at ASC, id ASC 最早一张;remove 为其余待删项)。*/
export interface DuplicateGroupOut {
  content_hash: string;
  size_bytes: number;
  keep: DuplicateAssetItem;
  remove: DuplicateAssetItem[];
  merged_labels: string[];
  reclaimable_bytes: number;
}

/** 单条失败/跳过明细(reason 固定 ASCII 键:read_failed / sensitive_forbidden /
 *  hash_mismatch / keep_not_earliest / not_found / wrong_project / purge_incomplete /
 *  purge_failed / already_gone;scan.failed_assets 与 clean.skipped/failed 三处
 *  按同一契约产出,勿改名)。*/
export interface DuplicateFailedItem {
  asset_id: string;
  filename: string;
  reason: string;
}

/** 检测响应(hashed_now_count = 本次懒计算并回写 content_hash 缓存的文件数;
 *  scan 异步作业化后不再由 POST scan 直接返回,改经 status 轮询的 result 字段下发)。*/
export interface DuplicateScanOut {
  project_id: string;
  total_active_files: number;
  candidate_files: number;
  hashed_now_count: number;
  duplicate_group_count: number;
  duplicate_file_count: number;
  reclaimable_bytes: number;
  groups: DuplicateGroupOut[];
  failed_assets: DuplicateFailedItem[];
}

/** POST scan 入队响应(scan 已异步作业化 §4.2:不再同步扫描,立即返回作业 id)。*/
export interface DuplicateScanStartOut { job_id: string }

/** 扫描作业进度(hashed = 已补算哈希文件数,total = 本轮需补算候选总数)。*/
export interface DuplicateScanProgress { hashed: number; total: number }

/** 扫描作业状态轮询响应(§4.2):done 时 result 与 DuplicateScanOut 同构;
 *  failed 时 error='locked' 表示项目级锁被 clean 持有(前端走 409 同款文案);
 *  not_found = 状态键已过期(TTL 3600s),需重新发起检测。*/
export interface DuplicateScanStatusOut {
  state: 'running' | 'done' | 'failed' | 'not_found';
  progress: DuplicateScanProgress | null;
  result: DuplicateScanOut | null;
  error: string | null;
}

/** 清理请求单组:keep + remove 须同 content_hash 且 keep 为组内最早一张(后端逐组重校验)。*/
export interface DuplicateCleanGroupIn {
  keep_asset_id: string;
  remove_asset_ids: string[];
  content_hash: string;
}

/** 清理请求体(总待删数后端有防御上限,超限拒绝)。*/
export interface DuplicateCleanIn {
  groups: DuplicateCleanGroupIn[];
}

/** 清理响应(skipped/failed 明细与 scan.failed_assets 同形)。*/
export interface DuplicateCleanOut {
  deleted_count: number;
  reclaimed_bytes: number;
  merged_group_count: number;
  skipped: DuplicateFailedItem[];
  failed: DuplicateFailedItem[];
}

export type ApprovalStatus = 'pending' | 'approved' | 'rejected' | 'revoked' | 'expired';
export type ApprovalAction = 'download' | 'access';
// #129: 加 folder 支持精细化临时 download 申请
export type ApprovalTargetType = 'sensitive_folder' | 'asset' | 'project' | 'folder';

export interface Approval {
  id: string;
  applicant_user_id: string;
  target_type: ApprovalTargetType;
  target_id: string;
  action: ApprovalAction;
  duration_seconds: number | null;
  reason: string;
  status: ApprovalStatus;
  feishu_instance_code: string | null;
  approver_user_id: string | null;
  decided_at: string | null;
  decision_note: string | null;
  created_at: string;
  // #136/#137: backend enrich — 资源名 + 父项目(folder/asset 导航用)
  target_name?: string | null;
  parent_project_id?: string | null;
  // 审批人视角:申请人姓名 + asset 目标所在 folder(跳转/溯源用)
  requester_name?: string | null;
  folder_id?: string | null;
}

export interface DownloadLink {
  url: string;
  expires_in: number;
  is_sensitive: boolean;
}

// ─── share(iter3;#154:飞书 IM 推送下线,纯链接分享)──────────────────────────
export interface ShareCreateOut {
  token: string;
  landing_url: string;
  expires_at: string;
}

export interface ShareResolve {
  kind: 'asset' | 'folder';
  target_id: string;
  sharer_name: string | null;
  expires_at: string;
  asset?: { id: string; filename: string; size_bytes: number; content_type: string | null };
  download_url?: string;
  download_expires_in?: number;
  folder?: { id: string; project_id: string; name: string; is_sensitive: boolean };
}

// ─── notifications(#153)─────────────────────────────────────────────────────
// upload_alert(2026-12-03 项目订阅):关注的『项目』有新素材上传时的站内提醒,
// link=项目文件夹页;桌面通知/横幅只对该 kind 弹(D11,不劫持其他类型)。
export type NotificationKind =
  | 'approval_pending'
  | 'approval_decided'
  | 'folder_invite'
  | 'share'
  | 'upload_alert';

export interface NotificationItem {
  id: string;
  kind: NotificationKind | string;
  title: string;
  body: string | null;
  link: string | null;
  read_at: string | null;
  created_at: string;
}

export interface NotificationsList {
  items: NotificationItem[];
  total: number;
  unread_count: number;
}

// ─── subscriptions(2026-12-03 项目订阅;/api/v1/subscriptions)───────────────
/** 通知方式(§5):channels ⊆ {app, wecom} 非空;含 wecom 时 wecom_webhook 必填。 */
export type SubscriptionChannel = 'app' | 'wecom';

/** GET/POST/PATCH /api/v1/subscriptions 行(镜像后端 SubscriptionOut;
 *  POST 按项目拆行逐条返回,故响应为 Subscription[])。 */
export interface Subscription {
  id: string;
  project_id: string;
  project_name: string;
  project_code: string;
  channels: SubscriptionChannel[];
  wecom_webhook: string | null;
  created_at: string;
  updated_at: string;
}

// ─── 百度网盘备份(方案 §5.2;/api/v1/baidu/backup/*)─────────────────────────
export type BaiduBindingStatus = 'active' | 'expired' | 'unbound';

/** GET /backup/binding → 绑定状态(§5.2 三字段;身份字段为方案 §5.1 uinfo 落库的展示扩展) */
export interface BaiduBinding {
  bound: boolean;
  status: BaiduBindingStatus;
  expires_at: string | null;
  // bind 时 uinfo 落库的百度账号身份;nickname 缺失时 UI 回退 uid。可选:兼容仅含三字段的响应
  nickname?: string | null;
  baidu_uid?: string | null;
}

/** GET /backup/netdisk/folders → 网盘条目(目录+文件,懒加载一层;排序后端做:目录前文件后) */
export interface BaiduNetdiskFolder {
  path: string;              // 绝对路径(以 / 开头;文件为父目录+文件名拼好的完整路径)
  name: string;
  is_dir: boolean;           // true=目录(可展开可选);false=文件(仅展示不可选)
  size_bytes: number | null; // 文件字节数;目录为 null
}

/** GET /backup/netdisk/folders 完整响应;truncated=聚合分页未取尽(仅显示部分内容) */
export interface BaiduNetdiskFoldersOut {
  list: BaiduNetdiskFolder[];
  truncated: boolean;
}

export type BaiduTaskStatus = 'enumerating' | 'running' | 'completed' | 'cancelled' | 'failed';

export interface BaiduBackupTask {
  id: string;
  source_dir: string;                    // 网盘所选目录绝对路径
  project_id: string;
  project_name?: string | null;          // 列表/明细展示用(后端 enrich)
  target_folder_id: string | null;       // 被删后置 NULL(SET NULL),UI 显示「(已删除)」
  target_folder_name?: string | null;    // 后端 enrich;NULL=目标夹已删除
  target_auto_created?: boolean;         // true=自动创建的承接夹(项目根语义)
  create_same_name_folder?: boolean;     // true=导入落 目标夹/<网盘目录末段名>(创建时开关;项目根模式恒 false)
  // 创建时刻检测:目标前缀与其他项目文件夹重叠(rtrim 归一比较,方案 W1)。创建响应恒返回;
  // 列表/详情侧为默认值 false/null(不回填),前端仅在创建流读用
  cross_project_prefix_overlap: boolean;
  overlap_project_names: string[] | null; // 命中时的对方项目名(≤3,无 ORDER BY);无命中为 null
  status: BaiduTaskStatus;
  // 接口派生字段(§3.1):活动中但当前无 runner 实际推进(排队中)——true 时状态 Tag 显示「排队中」
  queued?: boolean;
  fail_reason: string | null;
  total_files: number | null;
  done_files: number | null;
  failed_files: number | null;
  skipped_files: number | null;
  cancelled_files?: number | null;
  total_bytes: number | null;
  done_bytes: number;
  speed_bps: number;
  // 接口层按 speed_bps 计算;speed_bps<=0 → null,UI 显示「估算中」(§6)
  eta_seconds: number | null;
  // failed 任务中 non_retryable=false 的行数(「全部重试失败」按钮可用性;缺失时回退 failed_files>0)
  retryable_failed_files?: number | null;
  created_at: string;
  updated_at: string;
}

export interface BaiduTasksPage {
  items: BaiduBackupTask[];
  total: number;
}

export type BaiduFileStatus =
  | 'pending'
  | 'skipped_exists'
  | 'importing'
  | 'success'
  | 'failed'
  | 'cancelled';

export interface BaiduTaskFile {
  id: string;
  fs_id: number;
  source_path: string;                   // 原网盘绝对路径
  source_size: number;
  rel_path: string;                      // 相对 source_dir
  // 接口拼装的预计导入路径;NULL=目标夹已删除(UI 回退源路径并标注「(目标已删除)」)
  target_path: string | null;
  status: BaiduFileStatus;
  last_error: string | null;
  non_retryable: boolean;                // 结构性失败:重试置灰、retry-failed 排除
  overwrite?: boolean;                   // 覆盖导入标记(清除-再导入)
  attempts: number;
}

export interface BaiduTaskFilesPage {
  items: BaiduTaskFile[];
  total: number;
}

/** 复活型操作(retry-failed/单文件 retry/overwrite/random-suffix)202 响应。 */
export interface BaiduReviveOut {
  finalized: boolean;                    // true=已直接复位派发,false=交 worker 消费
  status: string;                        // 复活后的目标任务状态(enumerating/running)
}

// ─── 管理员备份任务视图(W3;/api/v1/admin/baidu-backup)───────────────────────
// 管理观测面看存量事实:不随 baidu_backup_enabled 门控;require_system_admin。
// 后端契约见 docs/qdev/2026-10-14-baidu-admin-observability.md 接口定义①②③。

/** 任务归属用户(join users;username 可空 —— 飞书账号无本地用户名,name NOT NULL)。 */
export interface AdminBaiduTaskUser {
  id: string;
  username: string | null;
  name: string;
}

/** 任务归属项目(join projects;FK RESTRICT,项目行总在)。 */
export interface AdminBaiduTaskProject {
  id: string;
  name: string;
}

/** 目标文件夹(夹已删 → null,target_folder_id SET NULL)。 */
export interface AdminBaiduTaskFolder {
  id: string;
  name: string;
}

/** GET /admin/baidu-backup/tasks 列表项(聚合列 NULL 序列化 0 兜底;fail_reason 截 200)。 */
export interface AdminBaiduTask {
  id: string;
  user: AdminBaiduTaskUser;
  status: BaiduTaskStatus;
  source_dir: string;
  project: AdminBaiduTaskProject;
  target_folder: AdminBaiduTaskFolder | null;
  create_same_name_folder?: boolean;     // true=导入落 目标夹/<网盘目录末段名>(创建时开关)
  total_files: number;
  done_files: number;
  failed_files: number;
  skipped_files: number;
  cancelled_files: number;
  total_bytes: number;
  done_bytes: number;
  created_at: string;
  updated_at: string;
  fail_reason: string | null;
  cancel_requested: boolean;
}

export interface AdminBaiduTasksPage {
  items: AdminBaiduTask[];
  total: number;
}

/** 详情里的当前绑定行(baidu_bindings;baidu_uid 为该表列名)。 */
export interface AdminBaiduTaskBinding {
  id: string;
  baidu_uid: string;
  status: BaiduBindingStatus;
}

/** GET /admin/baidu-backup/tasks/{id} = TaskItem + 绑定快照/当前绑定/取消原因/调度观测。 */
export interface AdminBaiduTaskDetail extends AdminBaiduTask {
  bound_baidu_uid: string | null;      // 创建时从 binding 快照(换绑甄别锚点)
  binding: AdminBaiduTaskBinding | null;
  cancel_reason: string | null;        // user_cancel / binding_replaced
  // (create_same_name_folder 继承自 AdminBaiduTask,此处不重声明)
  // ── 调度观测字段(BaiduBackupTask 列,均可空)──
  retry_count: number;                 // 复活次数
  enum_done: boolean;                  // 枚举完成标记(复活时复位 false 重枚举)
  dispatched_at: string | null;        // 最近派发时刻(NULL=从未派发)
  round_started_at: string | null;     // 轮起点(两次复活之间;48h 判停依据)
  lease_until: string | null;          // 租约到期(即心跳)
  runner_id: string | null;
}

/** GET /admin/baidu-backup/tasks/{id}/files 文件明细行(last_error 截 200)。 */
export interface AdminBaiduTaskFile {
  id: string;
  source_path: string;                   // 原网盘绝对路径
  rel_path: string;                      // 相对 source_dir
  status: BaiduFileStatus;
  bytes_done: number;
  attempts: number;
  non_retryable: boolean;
  last_error: string | null;
  asset_id: string | null;
  updated_at: string;
}

export interface AdminBaiduTaskFilesPage {
  items: AdminBaiduTaskFile[];
  total: number;
}

// ─── 审计(W2b;GET /api/v1/admin/audit)─────────────────────────────────────
/** 审计事件行(原 AdminAuditPage 页内接口上移;消费方:AdminAuditPage)。
 *  W2b(2026-10-17)补名:target_project_name / target_asset_filename 由后端按页内
 *  target_asset_id 集合批量反查回填;purge 后 asset 行已删 → null(前端回落显示
 *  UUID 片段,不报错)。可选 —— 旧后端无此字段,消费侧空值回落。 */
export interface AuditEvent {
  id: string;
  event_type: string;
  event_time: string;
  actor_user_id: string | null;
  actor_name: string | null;
  actor_open_id: string | null;
  target_asset_id: string | null;
  target_project_id: string | null;
  // W2b 反查补名(LEFT JOIN 口径,查不到回 null)
  target_asset_filename?: string | null;
  target_project_name?: string | null;
  target_minio_key: string | null;
  request_ip: string | null;
  details: Record<string, unknown>;
  // C 包(2026-10-19):UA 裸列透传(写入端已截 512,展示端前端再截断)
  user_agent?: string | null;
  // C 包(2026-10-19):details 白名单键批量补名(key=details 键名,value=纯显示名,
  // 不带类型后缀;查不到/垃圾值不进 dict)。可选 —— 旧后端无此字段,消费侧回落现行为。
  resolved_names?: Record<string, string>;
  // MCP 素材服务(2026-10-30):认证方式审计列。auth_method = "session" | "pat",
  // 存量行 / worker 写入行为 NULL —— 前端一律归一显示为 session(后端筛选与 CSV 同口径)。
  // auth_token_id 仅详情展示(行内只显示认证方式)。可选 —— 旧后端无此字段。
  auth_method?: string | null;
  auth_token_id?: string | null;
}

// ─── 登录风控(2026-10-28;GET /api/v1/admin/risk/locks,require_system_admin)──
// 契约照 risk-control-module-plan.md §3.1。user 维度按锁 key 的登录名形态(form)
// 反查账号:unique=唯一命中 / none=查无此人(typo、探测)/ ambiguous=name 重名歧义。

/** 锁 key 命中的账号行。⚠ username 可空(老飞书用户无本地登录名,tables.py username 列
 *  nullable;name 形态锁命中老用户时该行 username=null)—— 声明成 string 会在渲染层炸。 */
export interface RiskMatchedUser {
  id: string;
  username: string | null;
  name: string;
}

/** 被锁账号行(form = 锁 key 的登录名形态,小写;fail_count 为当前滚动窗口计数,非累计)。 */
export interface RiskUserLock {
  form: string;
  match: 'unique' | 'none' | 'ambiguous';
  // unique=1 条;ambiguous=全部命中;none=[]
  matched_users: RiskMatchedUser[];
  fail_count: number;
  lock_ttl_seconds: number;
}

/** 被锁 IP 行(unknown 为链路异常哨兵 IP,如实展示但页面须标注)。 */
export interface RiskIpLock {
  ip: string;
  fail_count: number;
  lock_ttl_seconds: number;
  // 近 24h 该 IP 登录失败用户名去重(小写;详情缺失事件不在此列)
  recent_failed_userforms: string[];
}

/** GET /admin/risk/locks 响应(两列表按 lock_ttl_seconds 降序;均空 = 当前无任何锁)。 */
export interface RiskLocksOut {
  users: RiskUserLock[];
  ips: RiskIpLock[];
}

/** POST /admin/risk/locks/ips/{ip}/unlock 响应(was_locked 严格语义 = 锁 key 曾存在;
 *  预判与 DEL 之间自然过期时 was_locked=true 但未实际清 key,幂等无害)。 */
export interface RiskIpUnlockOut {
  ip: string;
  was_locked: boolean;
}

// ─── MCP 素材服务(2026-10-30 方案 D2/D3/D5/D15;docs/qdev/2026-10-30-mcp-service.md)──
// 本组只做 Web:个人访问令牌(PAT)自助管理 + 管理后台 MCP 设置。App 本期不发版。

/** 系统 flag `mcp_channel` 的值(DB `system_flags.value` JSONB 结构;PUT 请求体同形)。
 *  与后端 `McpSettingsIn` 一致:enabled / max_concurrency / per_token_concurrency /
 *  per_token_rpm / per_ip_rpm。 */
export interface McpChannelConfig {
  enabled: boolean;
  max_concurrency: number;          // 1~8(全局在途上限;受 DB 连接池约束)
  per_token_concurrency: number;    // 1~8 且 ≤ max_concurrency
  per_token_rpm: number;            // 1~450
  per_ip_rpm: number;               // 1~900 且 ≥ 2 × per_token_rpm
}

/** GET /api/v1/auth/tokens 行(镜像后端 TokenOut;无明文 / token_hash)。 */
export interface PatToken {
  id: string;
  name: string;
  token_prefix: string;             // `mspat_` + 10 字符,仅用于列表识别
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
  // 默认列表(仅活跃)恒 null;?include_revoked=1 的历史行才有值。
  revoked_at?: string | null;
  // 后端响应期派生列(expires_at <= now),不落库。可选 —— 缺失时由
  // components/settings/token-status.ts 按 expires_at 自行派生。
  expired?: boolean;
}

/** POST /api/v1/auth/tokens 响应(镜像后端 TokenCreatedOut):token 明文仅此一次
 *  返回,后端附 Cache-Control: no-store。**不含 created_at/last_used_at。** */
export interface PatTokenCreated {
  id: string;
  name: string;
  token: string;
  token_prefix: string;
  expires_at: string;
}

/** GET /api/v1/auth/tokens 响应。方案未钉死信封:裸数组与 {items} 两种都兼容
 *  (归一化在 hooks.ts 的 unwrapList 内完成)。 */
export type PatTokenListResponse = PatToken[] | { items: PatToken[] };

/** GET /api/v1/admin/tokens 行:在 PAT 行上补归属用户,后台直接展示姓名/登录名。 */
export interface AdminPatToken extends PatToken {
  user_id: string;
  user_name: string | null;         // users.name
  username: string | null;          // users.username(username 可空 —— 老账号)
}

/** GET /api/v1/admin/tokens 响应(limit/offset 分页;total 兼容缺失)。 */
export type AdminPatTokenListResponse =
  | AdminPatToken[]
  | { items: AdminPatToken[]; total?: number; limit?: number; offset?: number };

/** GET/PUT /api/v1/admin/mcp-settings 响应:通道配置 + 实时指标。
 *  指标读取失败(Redis/计数异常)时字段为 null —— 不得拖死设置页(配置体正常返回)。 */
export interface McpSettingsOut extends McpChannelConfig {
  in_flight: number | null;               // ZCOUNT mcp:conc:global now +inf(与闸判定同口径)
  today_success: number | null;           // mcp:stats:requests:{UTC yyyyMMdd}
  today_rejected_policy: number | null;   // 关闭类/策略类拒绝
  today_rejected_quota: number | null;    // 配额类拒绝(IP/RPM/并发)
  rejected_infra_since_start: number | null; // 进程内,重启清零
  dynamic_signers_cap_hits: number | null;   // 动态预签名缓存打满回落静态的次数(进程内)
}
