/**
 * ExplorerToolbar — PC 顶部双态工具栏(容器级固定操作 + 勾选动态批量条 + 三视图切换)。
 * 方案出处:docs/qdev/2026-12-10-pc-project-explorer-and-folder-search.md §5.5 第 16 条。
 *
 * 三区布局:
 *  - 左区:全选 Checkbox(作用于当前页可见「直接子文件夹第 1 页 + 当前页文件」,
 *    checked/indeterminate 按可见 id 与双选集交集精确派生)+ 计数文案
 *    (未选 `共 X 个文件夹，Y 个文件`,项目根 `共 X 个文件夹`;已选 `已选 A 个文件夹、
 *    B 个文件` + 取消选择)。
 *  - 中区:勾选后动态出现的批量操作条 — 任选 ≥1:`打包下载`;仅选 1 项:`详情`;
 *    仅选文件:`打标/前缀/移动/删除`(权限门控禁用 + Tooltip);仅选单文件夹:
 *    `重命名/移动/权限/删除`;混合勾选仅启用打包下载,其余隐藏并提示
 *    「批量编辑请仅勾选文件」。
 *  - 右区:三视图切换(FolderViewModeSwitch 复用)+ 新建文件夹 / 上传 / 刷新 /
 *    重复文件(canCleanDuplicates 门控,打开项目级检测清理弹窗)/
 *    回收站(canSeeTrash + trashCount 徽标)/ 成员 / 删除项目(canDeleteProject + Popconfirm)。
 *
 * 职责边界:本组件不调任何 API、不持有业务状态;所有操作以回调 props 由页面注入。
 * 权限门控按现有 ProjectDetailPage 同款口径在组件内派生(根目录用 project.my_roles +
 * is_system_admin,文件夹内用 currentFolder.my_can_* / my_delete_grant;后端仍强制校验)。
 */
import { Badge, Button, Checkbox, Popconfirm, Tooltip } from 'antd';
import {
  Archive, CopyCheck, Download, FileText, FolderInput, FolderPlus, Key, Pencil,
  RotateCw, Tags, Trash2, Type, Upload, Users as UsersIcon,
} from 'lucide-react';
import type { CSSProperties } from 'react';
import type { Folder, Project } from '../api/types';
import type { FolderViewMode } from '../hooks/use-view-mode';
import { FolderViewModeSwitch } from './FolderViewModeSwitch';

// ─── Props ──────────────────────────────────────────────────────────────────
export interface ExplorerToolbarProps {
  // ── 数据上下文 ──
  /** 当前项目(根目录按钮门控用 my_roles 派生)。*/
  project?: Project;
  /** 当前所在目录;undefined = 项目根(根下无文件,上传禁用、文件类批量条不出现)。*/
  currentFolder?: Folder;
  /** 当前用户是否系统 admin(根目录权限派生直通)。*/
  isSystemAdmin?: boolean;

  // ── 选择状态(全选作用域 = 当前页可见子文件夹第 1 页 + 当前页文件)──
  /** 当前页可见的直接子文件夹 id(仅第 1 页;文件夹列表不分页故第 1 页 = 全部直接子夹)。*/
  visibleFolderIds: string[];
  /** 当前页文件 id(分页窗口内)。*/
  visibleAssetIds: string[];
  /** 已选文件夹 id(双选集之一)。*/
  selectedFolderIds: string[];
  /** 已选文件 id(双选集之二)。*/
  selectedAssetIds: string[];
  /** 当前目录全部直接子文件夹数(计数文案 X)。*/
  folderCount: number;
  /** 当前目录文件总数(分页 total,计数文案 Y)。*/
  assetCount: number;
  /** 仅选中 1 个文件夹时的 Folder 对象(单夹批量条;其余场景忽略)。*/
  selectedFolder?: Folder | null;
  /** 选中的那个文件夹是否含直接子文件夹(禁删判定;列表端点无子夹信息时由页面注入)。*/
  selectedFolderHasChildren?: boolean;

  // ── 选择操作 ──
  /** 全选/全不选当前页可见项(checked=true 并入全部可见 id,false 剔除可见 id)。*/
  onSelectAll: (checked: boolean) => void;
  onClearSelection: () => void;

  // ── 视图 ──
  viewMode: FolderViewMode;
  onViewModeChange: (mode: FolderViewMode) => void;

  // ── 容器级固定操作(右区)──
  onNewFolder: () => void;
  onUpload: () => void;
  onRefresh: () => void;
  /** 重复文件检测入口显隐(页面按 is_duplicate_cleaner ?? is_system_admin 传;false 不渲染)。*/
  canCleanDuplicates?: boolean;
  /** 打开项目级重复文件检测/清理弹窗。*/
  onOpenDuplicates?: () => void;
  /** 回收站入口显隐(页面按 canSeeTrash 传;false 不渲染)。*/
  canSeeTrash?: boolean;
  trashCount?: number;
  onTrash?: () => void;
  onMembers?: () => void;
  /** 删除项目显隐(canDeleteProject;false 不渲染)。*/
  canDeleteProject?: boolean;
  onDeleteProject?: () => void;

  // ── 批量操作(中区勾选动态条;与右键菜单共用同一套页面回调)──
  onBatchDownload: () => void;
  batchDownloadBusy?: boolean;
  /** 打开右侧属性/权限 Drawer(仅选 1 项时的「详情」快捷钮)。*/
  onInspect: () => void;
  onBatchTag: () => void;
  onBatchPrefix: () => void;
  onBatchMove: () => void;
  onBatchDelete: () => void;

  // ── 单文件夹操作(仅选单文件夹;与右键菜单共用同一套页面回调)──
  onRenameFolder: (folder: Folder) => void;
  onMoveFolder: (folder: Folder) => void;
  onFolderPerms: (folder: Folder) => void;
  onDeleteFolder: (folder: Folder) => void;
}

// ─── 权限门控派生(与 ProjectDetailPage 既有口径一致)─────────────────────────
interface Gates {
  /** 上下文上传权(根 = project uploader/admin;夹内 = my_can_upload)。*/
  canUpload: boolean;
  /** 上下文管理权(根 = project admin;夹内 = my_can_admin)。*/
  canAdmin: boolean;
  /** 文件删除闸(夹内 = my_can_admin ∨ my_delete_grant)。*/
  canDeleteFiles: boolean;
  /** 普通夹删除上下文授权(夹内 can_upload ∨ my_delete_grant;根回落 canUpload)。*/
  canDeleteFolderCtx: boolean;
}

function deriveGates(
  isAtRoot: boolean, currentFolder: Folder | undefined,
  project: Project | undefined, isSystemAdmin: boolean,
): Gates {
  if (isAtRoot) {
    const roles = project?.my_roles ?? [];
    const canUpload = isSystemAdmin || roles.includes('admin') || roles.includes('uploader');
    const canAdmin = isSystemAdmin || roles.includes('admin');
    return { canUpload, canAdmin, canDeleteFiles: false, canDeleteFolderCtx: canUpload };
  }
  const canUpload = currentFolder?.my_can_upload === true;
  const canAdmin = currentFolder?.my_can_admin === true;
  const deleteGrant = currentFolder?.my_delete_grant === true;
  return { canUpload, canAdmin, canDeleteFiles: canAdmin || deleteGrant, canDeleteFolderCtx: canUpload || deleteGrant };
}

// ─── 样式 ──────────────────────────────────────────────────────────────────
const BAR_STYLE: CSSProperties = {
  display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap',
  padding: '8px 16px', borderBottom: '1px solid var(--ms-hairline-soft)',
  background: 'var(--ms-canvas)', minHeight: 44,
};

const COUNT_TEXT_STYLE: CSSProperties = { fontSize: 12.5, color: 'var(--ms-ink-muted)', flexShrink: 0 };

const HINT_STYLE: CSSProperties = {
  fontSize: 12, color: 'var(--ms-ink-subtle)', flexShrink: 0,
};

const NO_UPLOAD_TIP = '无上传权限 — 请联系项目管理员授 uploader 角色';
const NO_DELETE_TIP = '无删除权限(需管理员角色或删除授权)';
const NO_EDIT_TIP = '无编辑权限(需上传权限)';

// ─── 组件 ──────────────────────────────────────────────────────────────────
export function ExplorerToolbar({
  project, currentFolder, isSystemAdmin,
  visibleFolderIds, visibleAssetIds, selectedFolderIds, selectedAssetIds,
  folderCount, assetCount, selectedFolder, selectedFolderHasChildren,
  onSelectAll, onClearSelection,
  viewMode, onViewModeChange,
  onNewFolder, onUpload, onRefresh,
  canCleanDuplicates, onOpenDuplicates,
  canSeeTrash, trashCount, onTrash, onMembers, canDeleteProject, onDeleteProject,
  onBatchDownload, batchDownloadBusy, onInspect,
  onBatchTag, onBatchPrefix, onBatchMove, onBatchDelete,
  onRenameFolder, onMoveFolder, onFolderPerms, onDeleteFolder,
}: ExplorerToolbarProps) {
  const isAtRoot = !currentFolder;
  const gates = deriveGates(isAtRoot, currentFolder, project, isSystemAdmin === true);

  // 全选派生:按「可见 id 与双选集交集」精确计算(跨页保留的其它页选中不影响勾选态)
  const visibleTotal = visibleFolderIds.length + visibleAssetIds.length;
  const visibleIdSet = new Set([...visibleFolderIds, ...visibleAssetIds]);
  let visibleSelected = 0;
  for (const id of selectedFolderIds) if (visibleIdSet.has(id)) visibleSelected += 1;
  for (const id of selectedAssetIds) if (visibleIdSet.has(id)) visibleSelected += 1;
  const allChecked = visibleTotal > 0 && visibleSelected === visibleTotal;
  const someVisibleSelected = visibleSelected > 0 && visibleSelected < visibleTotal;

  // 选区形态
  const folderSel = selectedFolderIds.length;
  const assetSel = selectedAssetIds.length;
  const totalSel = folderSel + assetSel;
  const hasSelection = totalSel > 0;
  const onlyFiles = folderSel === 0 && assetSel > 0;
  const singleFolder = folderSel === 1 && assetSel === 0;
  const mixed = folderSel > 0 && assetSel > 0;

  // 计数文案
  const countText = hasSelection
    ? (folderSel > 0 && assetSel > 0
      ? `已选 ${folderSel} 个文件夹、${assetSel} 个文件`
      : folderSel > 0
        ? `已选 ${folderSel} 个文件夹`
        : `已选 ${assetSel} 个文件`)
    : (isAtRoot
      ? `共 ${folderCount} 个文件夹`
      : `共 ${folderCount} 个文件夹，${assetCount} 个文件`);

  // 右区容器级门控
  const newFolderAllowed = isAtRoot
    ? gates.canUpload
    : !currentFolder?.is_sensitive && gates.canUpload;
  const newFolderTip = isAtRoot
    ? (gates.canUpload ? '' : NO_UPLOAD_TIP)
    : currentFolder?.is_sensitive
      ? '敏感目录不支持嵌套子目录'
      : (gates.canUpload ? '' : NO_UPLOAD_TIP);
  const uploadAllowed = !isAtRoot && gates.canUpload;
  const uploadTip = isAtRoot ? '请先进入文件夹再上传' : (gates.canUpload ? '' : NO_UPLOAD_TIP);

  // 单文件夹操作门控(列表端点不回填子夹 my_can_* → 依据 OpenFGA 继承用父夹上下文
  // 权限做初态;后端 enforce 兜底)
  const canRenameSel = !!selectedFolder
    && (selectedFolder.is_sensitive ? gates.canAdmin : gates.canUpload);
  const canMoveSel = !!selectedFolder && !selectedFolder.is_sensitive && gates.canUpload;
  const canDeleteSel = !!selectedFolder
    && (selectedFolder.is_sensitive ? gates.canAdmin : gates.canDeleteFolderCtx);
  const selFolderEmpty = !!selectedFolder
    && (selectedFolder.subtree_file_count ?? 0) === 0
    && selectedFolderHasChildren !== true;
  const selFolderDeleteTip = !selFolderEmpty
    ? '文件夹非空 — 请先删除内部子文件夹与文件'
    : (canDeleteSel ? '删除文件夹(不可恢复)' : NO_DELETE_TIP);

  return (
    <div style={BAR_STYLE}>
      {/* ── 左区:全选 + 计数 ── */}
      <Checkbox
        aria-label="全选当前页"
        indeterminate={someVisibleSelected}
        checked={allChecked}
        onChange={(e) => onSelectAll(e.target.checked)}
      />
      <span style={COUNT_TEXT_STYLE}>{countText}</span>
      {hasSelection && (
        <Button type="link" size="small" style={{ padding: 0 }} onClick={onClearSelection}>
          取消选择
        </Button>
      )}

      <div style={{ flex: 1 }} />

      {/* ── 中区:勾选动态批量条 ── */}
      {hasSelection && (
        <Tooltip title="将所选文件夹连同内部目录结构与文件打包为一个 ZIP 下载">
          <Button
            size="small"
            icon={<Download size={13} strokeWidth={2} />}
            loading={batchDownloadBusy}
            onClick={onBatchDownload}
          >
            打包下载
          </Button>
        </Tooltip>
      )}
      {totalSel === 1 && (
        <Tooltip title="查看详情 / 编辑标签与备注">
          <Button size="small" icon={<FileText size={13} strokeWidth={2} />} onClick={onInspect}>
            详情
          </Button>
        </Tooltip>
      )}
      {onlyFiles && !isAtRoot && (
        <>
          <Tooltip title={gates.canUpload ? '' : NO_EDIT_TIP}>
            <Button size="small" icon={<Tags size={13} strokeWidth={2} />}
                    disabled={!gates.canUpload} onClick={onBatchTag}>
              打标 {assetSel}
            </Button>
          </Tooltip>
          <Tooltip title={gates.canUpload ? '' : NO_EDIT_TIP}>
            <Button size="small" icon={<Type size={13} strokeWidth={2} />}
                    disabled={!gates.canUpload} onClick={onBatchPrefix}>
              前缀 {assetSel}
            </Button>
          </Tooltip>
          <Tooltip title={gates.canUpload ? '' : NO_EDIT_TIP}>
            <Button size="small" icon={<FolderInput size={13} strokeWidth={2} />}
                    disabled={!gates.canUpload} onClick={onBatchMove}>
              移动 {assetSel}
            </Button>
          </Tooltip>
          <Popconfirm
            title={`删除 ${assetSel} 个文件?`}
            description="软删除;管理员可在回收站恢复或彻底清除"
            okText="删除" okButtonProps={{ danger: true }}
            disabled={!gates.canDeleteFiles}
            onConfirm={onBatchDelete}
          >
            <Tooltip title={gates.canDeleteFiles ? '' : NO_DELETE_TIP}>
              <Button size="small" danger icon={<Trash2 size={13} strokeWidth={2} />}
                      disabled={!gates.canDeleteFiles}>
                删除 {assetSel}
              </Button>
            </Tooltip>
          </Popconfirm>
        </>
      )}
      {singleFolder && selectedFolder && (
        <>
          <Tooltip title={canRenameSel ? '' : selectedFolder.is_sensitive ? '敏感目录重命名需管理权限' : NO_EDIT_TIP}>
            <Button size="small" icon={<Pencil size={13} strokeWidth={2} />}
                    disabled={!canRenameSel} onClick={() => onRenameFolder(selectedFolder)}>
              重命名
            </Button>
          </Tooltip>
          <Tooltip title={canMoveSel ? '' : selectedFolder.is_sensitive ? '敏感目录禁移动' : NO_EDIT_TIP}>
            <Button size="small" icon={<FolderInput size={13} strokeWidth={2} />}
                    disabled={!canMoveSel} onClick={() => onMoveFolder(selectedFolder)}>
              移动
            </Button>
          </Tooltip>
          <Tooltip title="属性与权限管理">
            <Button size="small" icon={<Key size={13} strokeWidth={2} />}
                    onClick={() => onFolderPerms(selectedFolder)}>
              权限
            </Button>
          </Tooltip>
          {/* 无 Popconfirm:onDeleteFolder 页面侧已有 modal.confirm(右键删除同一条确认
              链路),这里再包一层会连弹两个确认框 */}
          <Tooltip title={selFolderDeleteTip}>
            <Button size="small" danger icon={<Trash2 size={13} strokeWidth={2} />}
                    disabled={!canDeleteSel || !selFolderEmpty}
                    onClick={() => onDeleteFolder(selectedFolder)}>
              删除
            </Button>
          </Tooltip>
        </>
      )}
      {mixed && <span style={HINT_STYLE}>批量编辑请仅勾选文件</span>}

      <div style={{ flex: 1 }} />

      {/* ── 右区:容器级固定操作 ── */}
      <FolderViewModeSwitch value={viewMode} onChange={onViewModeChange} />
      <Tooltip title={newFolderTip}>
        <Button size="small" icon={<FolderPlus size={13} strokeWidth={2} />}
                disabled={!newFolderAllowed} onClick={onNewFolder}>
          新建文件夹
        </Button>
      </Tooltip>
      <Tooltip title={uploadTip}>
        <Button type="primary" size="small" icon={<Upload size={13} strokeWidth={2} />}
                disabled={!uploadAllowed} onClick={onUpload}>
          上传
        </Button>
      </Tooltip>
      <Button size="small" icon={<RotateCw size={13} strokeWidth={2} />} onClick={onRefresh}>
        刷新
      </Button>
      {canCleanDuplicates && onOpenDuplicates && (
        <Tooltip title="按文件内容哈希检测整个项目的重复文件">
          <Button size="small" icon={<CopyCheck size={13} strokeWidth={2} />} onClick={onOpenDuplicates}>重复文件</Button>
        </Tooltip>
      )}
      {canSeeTrash && onTrash && (
        <Badge count={trashCount ?? 0} size="small" offset={[-4, 2]}>
          <Button size="small" icon={<Archive size={13} strokeWidth={2} />} onClick={onTrash}>
            回收站
          </Button>
        </Badge>
      )}
      {onMembers && (
        <Button size="small" icon={<UsersIcon size={13} strokeWidth={2} />} onClick={onMembers}>
          成员
        </Button>
      )}
      {canDeleteProject && onDeleteProject && (
        <Popconfirm
          title={`删除项目「${project?.name ?? ''}」?`}
          description="删除后所有成员均不可见;数据保留,可在项目列表「已删除项目」中恢复"
          okText="删除" okButtonProps={{ danger: true }}
          onConfirm={onDeleteProject}
        >
          <Button size="small" danger icon={<Trash2 size={13} strokeWidth={2} />}>
            删除项目
          </Button>
        </Popconfirm>
      )}
    </div>
  );
}
