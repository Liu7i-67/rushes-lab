/**
 * ExplorerContextMenu.items — 右键菜单四态的菜单项清单构建(纯函数,无组件、无副作用)。
 * 方案出处:docs/qdev/2026-12-10-pc-project-explorer-and-folder-search.md §5.5 第 17 条
 * 「四类菜单项完整清单」。拆出本文件使 ExplorerContextMenu.tsx 保持 ≤500 行。
 *
 * 约定:
 *  - 权限门控一律「禁用 + Tooltip」(context 传 false = 明确禁用;undefined = 按放行渲染,
 *    由后端 enforce 兜底);仅两处按文档语义做条件隐藏:folder「新建子文件夹」(仅非敏感夹
 *    且上下文有上传权)、asset「申请下载权限」(仅 !folder#can_download 时显示)。
 *  - 回调缺省(undefined)时对应菜单项整体不渲染,页面可按需渐进接线。
 *  - 禁用条件:下载文件夹 subtree_file_count===0;删除文件夹 非空(子树计数 >0 或含
 *    直接子文件夹);打标/前缀/移动类 can_edit 口径;删除类 can_delete 口径。
 */
import type { MenuProps } from 'antd';
import {
  Copy, Download, Eye, FileDown, FileText, FolderInput, FolderOpen, FolderPlus,
  Hash, KeyRound, LayoutTemplate, Pencil, RotateCw, Settings, Share2, Tags,
  Trash2, Type, Upload, X,
} from 'lucide-react';
import type { ReactNode } from 'react';
import type { Asset, Folder } from '../api/types';
import type { FolderViewMode } from '../hooks/use-view-mode';
import { isLivpAsset } from '../lib/asset-download';

const NO_UPLOAD_TIP = '无上传权限 — 请联系项目管理员授 uploader 角色';
const NO_EDIT_TIP = '无编辑权限(需上传权限)';
const NO_DELETE_TIP = '无删除权限(需管理员角色或删除授权)';

// ─── 类型契约(页面整合包从这里 import)──────────────────────────────────────
export type ExplorerContextMenuKind = 'folder' | 'asset' | 'multi' | 'blank';

/** 菜单目标上下文与权限门控(undefined 权限字段 = 按放行渲染,后端兜底)。*/
export interface ExplorerContextMenuContext {
  kind: ExplorerContextMenuKind;
  /** kind='folder' 的目标文件夹。*/
  folder?: Folder | null;
  /** 目标夹是否含直接子文件夹(列表端点不回子夹,由页面用 folders 派生注入;禁删判定)。*/
  folderHasChildFolders?: boolean;
  /** kind='asset' 的目标文件。*/
  asset?: Asset | null;
  /** 目标文件在当前页列表中的下标(预览定位用,可选)。*/
  assetIndex?: number;
  /** kind='multi' 的选中文件夹数(打包下载 label)。*/
  multiFolderCount?: number;
  /** kind='multi' 的选中文件数。*/
  multiAssetCount?: number;
  /** 上下文上传权(新建子夹/上传/空白区新建文件夹)。*/
  canUpload?: boolean;
  /** 当前所在目录是否敏感夹(空白区「新建文件夹」禁用提示)。*/
  insideSensitiveFolder?: boolean;
  /** 是否处于文件夹内(blank「上传文件」仅夹内显示;undefined = 视为夹内)。*/
  insideFolder?: boolean;
  /** 文件打标/前缀/移动 门控。*/
  canEditFiles?: boolean;
  /** 文件删除 门控。*/
  canDeleteFiles?: boolean;
  /** 目标夹重命名 门控(非敏感 can_upload / 敏感 can_admin)。*/
  canManageFolder?: boolean;
  /** 目标夹移动 门控(非敏感 + can_upload)。*/
  canMoveFolder?: boolean;
  /** 目标夹删除入口显隐门控(false 不渲染该项)。*/
  canDeleteFolder?: boolean;
  /** 目标文件下载权(false 时显示「申请下载权限」)。*/
  canDownloadAsset?: boolean;
  /** blank 视图子菜单选中态。*/
  viewMode?: FolderViewMode;
}

/** 全部菜单动作回调;未接线的回调对应菜单项自动隐藏。*/
export interface ExplorerContextMenuCallbacks {
  // folder 单体
  onOpenFolder?: (f: Folder) => void;
  onDownloadFolder?: (f: Folder) => void;
  onNewSubFolder?: (f: Folder) => void;
  onRenameFolder?: (f: Folder) => void;
  onMoveFolder?: (f: Folder) => void;
  onShareFolder?: (f: Folder) => void;
  onInspectFolder?: (f: Folder) => void;
  onDeleteFolder?: (f: Folder) => void;
  // asset 单体
  onPreviewAsset?: (a: Asset, index?: number) => void;
  onDownloadAsset?: (a: Asset) => void;
  onDownloadLivpOriginal?: (a: Asset) => void;
  onInspectAsset?: (a: Asset) => void;
  onTagAsset?: (a: Asset) => void;
  onPrefixAsset?: (a: Asset) => void;
  onMoveAsset?: (a: Asset) => void;
  onShareAsset?: (a: Asset) => void;
  onRequestDownloadAccess?: (a: Asset) => void;
  onDeleteAsset?: (a: Asset) => void;
  // multi 批量
  onBatchDownload?: () => void;
  onBatchTag?: () => void;
  onBatchPrefix?: () => void;
  onBatchMove?: () => void;
  onBatchDelete?: () => void;
  onClearSelection?: () => void;
  // blank 空白区
  onNewFolder?: () => void;
  onUpload?: () => void;
  onRefresh?: () => void;
  onViewModeChange?: (m: FolderViewMode) => void;
}

type MenuItem = NonNullable<MenuProps['items']>[number];

/** 禁用原因 Tooltip:AntD Menu item 无原生 tooltip,借 label 上的 title 呈现。*/
function tipped(label: string, tip?: string): ReactNode {
  return tip ? <span title={tip}>{label}</span> : label;
}

function ico(node: ReactNode): ReactNode {
  return <span style={{ display: 'inline-flex', width: 14, justifyContent: 'center' }}>{node}</span>;
}

const ICON_PROPS = { size: 14, strokeWidth: 1.8 } as const;

// ─── folder 单体(10 项)────────────────────────────────────────────────────
export function buildFolderMenuItems(
  ctx: ExplorerContextMenuContext, cb: ExplorerContextMenuCallbacks,
): MenuProps['items'] {
  const f = ctx.folder;
  if (!f) return [];
  const subtree = f.subtree_file_count ?? 0;
  const hasChildren = ctx.folderHasChildFolders === true;
  const folderEmpty = subtree === 0 && !hasChildren;
  const items: MenuItem[] = [];

  if (cb.onOpenFolder) {
    items.push({ key: 'open', icon: ico(<FolderOpen {...ICON_PROPS} />), label: '打开' });
  }
  if (cb.onDownloadFolder) {
    items.push({
      key: 'download-folder',
      icon: ico(<Download {...ICON_PROPS} />),
      disabled: subtree === 0,
      label: tipped('下载文件夹 (ZIP)', subtree === 0 ? '空文件夹,没有可下载的文件' : undefined),
    });
  }
  items.push({ type: 'divider' });
  // 仅非敏感夹且当前上下文有上传权才出现(防敏感夹嵌套子夹的历史 FGA 孤儿)
  if (cb.onNewSubFolder && !f.is_sensitive && ctx.canUpload !== false) {
    items.push({ key: 'new-subfolder', icon: ico(<FolderPlus {...ICON_PROPS} />), label: '新建子文件夹' });
  }
  if (cb.onRenameFolder) {
    const locked = ctx.canManageFolder === false;
    items.push({
      key: 'rename',
      icon: ico(<Pencil {...ICON_PROPS} />),
      disabled: locked,
      label: tipped('重命名', locked ? (f.is_sensitive ? '敏感目录重命名需管理权限' : NO_EDIT_TIP) : undefined),
    });
  }
  // 敏感源禁移动(FGA parent 必挂 project,后端 enforce)
  if (cb.onMoveFolder && !f.is_sensitive) {
    const locked = ctx.canMoveFolder === false;
    items.push({
      key: 'move',
      icon: ico(<FolderInput {...ICON_PROPS} />),
      disabled: locked,
      label: tipped('移动到', locked ? NO_EDIT_TIP : undefined),
    });
  }
  if (cb.onShareFolder) {
    items.push({ key: 'share-folder', icon: ico(<Share2 {...ICON_PROPS} />), label: '分享文件夹' });
  }
  if (cb.onInspectFolder) {
    items.push({ key: 'inspect-folder', icon: ico(<Settings {...ICON_PROPS} />), label: '属性与权限管理' });
  }
  items.push({ type: 'divider' });
  if (cb.onDeleteFolder && ctx.canDeleteFolder !== false) {
    items.push({
      key: 'delete-folder',
      icon: ico(<Trash2 {...ICON_PROPS} />),
      danger: true,
      disabled: !folderEmpty,
      label: tipped('删除文件夹', folderEmpty ? undefined : '文件夹非空 — 请先删除内部子文件夹与文件'),
    });
  }
  return items;
}

// ─── asset 单体(11 项)────────────────────────────────────────────────────
export function buildAssetMenuItems(
  ctx: ExplorerContextMenuContext, cb: ExplorerContextMenuCallbacks,
): MenuProps['items'] {
  const a = ctx.asset;
  if (!a) return [];
  const noEdit = ctx.canEditFiles === false;
  const noDelete = ctx.canDeleteFiles === false;
  const items: MenuItem[] = [];

  if (cb.onPreviewAsset) {
    items.push({ key: 'preview', icon: ico(<Eye {...ICON_PROPS} />), label: '预览' });
  }
  if (cb.onDownloadAsset) {
    items.push({ key: 'download', icon: ico(<Download {...ICON_PROPS} />), label: '下载' });
  }
  if (cb.onDownloadLivpOriginal && isLivpAsset(a)) {
    items.push({ key: 'download-livp', icon: ico(<FileDown {...ICON_PROPS} />), label: '下载源文件 (.livp)' });
  }
  items.push({ type: 'divider' });
  if (cb.onInspectAsset) {
    items.push({ key: 'inspect-asset', icon: ico(<FileText {...ICON_PROPS} />), label: '查看详情 / 编辑标签与备注' });
  }
  if (cb.onTagAsset) {
    items.push({
      key: 'tag', icon: ico(<Tags {...ICON_PROPS} />), disabled: noEdit,
      label: tipped('打标', noEdit ? NO_EDIT_TIP : undefined),
    });
  }
  if (cb.onPrefixAsset) {
    items.push({
      key: 'prefix', icon: ico(<Type {...ICON_PROPS} />), disabled: noEdit,
      label: tipped('修改前缀', noEdit ? NO_EDIT_TIP : undefined),
    });
  }
  if (cb.onMoveAsset) {
    items.push({
      key: 'move-asset', icon: ico(<FolderInput {...ICON_PROPS} />), disabled: noEdit,
      label: tipped('移动到', noEdit ? NO_EDIT_TIP : undefined),
    });
  }
  if (cb.onShareAsset) {
    items.push({ key: 'share-asset', icon: ico(<Share2 {...ICON_PROPS} />), label: '分享' });
  }
  // 仅无下载权时显示(把审批入口显式摆出来,同 AssetSummaryPanel 口径)
  if (cb.onRequestDownloadAccess && ctx.canDownloadAsset === false) {
    items.push({ key: 'request-access', icon: ico(<KeyRound {...ICON_PROPS} />), label: '申请下载权限' });
  }
  items.push({ key: 'copy-id', icon: ico(<Copy {...ICON_PROPS} />), label: '复制文件 ID' });
  items.push({ key: 'copy-key', icon: ico(<Hash {...ICON_PROPS} />), label: '复制存储 Key' });
  items.push({ type: 'divider' });
  if (cb.onDeleteAsset) {
    items.push({
      key: 'delete-asset', icon: ico(<Trash2 {...ICON_PROPS} />), danger: true, disabled: noDelete,
      label: tipped('删除', noDelete ? NO_DELETE_TIP : undefined),
    });
  }
  return items;
}

// ─── multi 批量 ────────────────────────────────────────────────────────────
export function buildMultiMenuItems(
  ctx: ExplorerContextMenuContext, cb: ExplorerContextMenuCallbacks,
): MenuProps['items'] {
  const folderN = ctx.multiFolderCount ?? 0;
  const assetN = ctx.multiAssetCount ?? 0;
  const noEdit = ctx.canEditFiles === false;
  const noDelete = ctx.canDeleteFiles === false;
  const items: MenuItem[] = [];

  if (cb.onBatchDownload) {
    items.push({
      key: 'batch-download',
      icon: ico(<Download {...ICON_PROPS} />),
      label: `打包下载所选 ${folderN + assetN} 项 (ZIP)`,
    });
  }
  // 文件夹/文件混合勾选仅保留打包下载,文件专属批量操作不出现(语义防歧义)
  if (folderN === 0 && assetN > 0) {
    if (cb.onBatchTag) {
      items.push({
        key: 'batch-tag', icon: ico(<Tags {...ICON_PROPS} />), disabled: noEdit,
        label: tipped('批量打标', noEdit ? NO_EDIT_TIP : undefined),
      });
    }
    if (cb.onBatchPrefix) {
      items.push({
        key: 'batch-prefix', icon: ico(<Type {...ICON_PROPS} />), disabled: noEdit,
        label: tipped('批量修改前缀', noEdit ? NO_EDIT_TIP : undefined),
      });
    }
    if (cb.onBatchMove) {
      items.push({
        key: 'batch-move', icon: ico(<FolderInput {...ICON_PROPS} />), disabled: noEdit,
        label: tipped('批量移动到', noEdit ? NO_EDIT_TIP : undefined),
      });
    }
    if (cb.onBatchDelete) {
      items.push({
        key: 'batch-delete', icon: ico(<Trash2 {...ICON_PROPS} />), danger: true, disabled: noDelete,
        label: tipped('批量删除', noDelete ? NO_DELETE_TIP : undefined),
      });
    }
  }
  items.push({ type: 'divider' });
  if (cb.onClearSelection) {
    items.push({ key: 'clear-selection', icon: ico(<X {...ICON_PROPS} />), label: '取消全选' });
  }
  return items;
}

// ─── blank 空白区 ──────────────────────────────────────────────────────────
export function buildBlankMenuItems(
  ctx: ExplorerContextMenuContext, cb: ExplorerContextMenuCallbacks,
): MenuProps['items'] {
  const items: MenuItem[] = [];

  if (cb.onNewFolder) {
    const sensitiveBlocked = ctx.insideSensitiveFolder === true;
    const noPerm = ctx.canUpload === false;
    items.push({
      key: 'new-folder',
      icon: ico(<FolderPlus {...ICON_PROPS} />),
      disabled: sensitiveBlocked || noPerm,
      label: tipped(
        '新建文件夹',
        sensitiveBlocked ? '敏感目录不支持嵌套子目录' : noPerm ? NO_UPLOAD_TIP : undefined,
      ),
    });
  }
  if (cb.onUpload && ctx.insideFolder !== false) {
    const noPerm = ctx.canUpload === false;
    items.push({
      key: 'upload',
      icon: ico(<Upload {...ICON_PROPS} />),
      disabled: noPerm,
      label: tipped('上传文件', noPerm ? NO_UPLOAD_TIP : undefined),
    });
  }
  if (cb.onRefresh) {
    items.push({ key: 'refresh', icon: ico(<RotateCw {...ICON_PROPS} />), label: '刷新' });
  }
  if (cb.onViewModeChange) {
    const vm = ctx.viewMode ?? 'detail';
    items.push({
      key: 'view',
      icon: ico(<LayoutTemplate {...ICON_PROPS} />),
      label: '视图切换',
      children: [
        { key: 'view-detail', label: vm === 'detail' ? '✓ 详情' : '详情' },
        { key: 'view-small', label: vm === 'small' ? '✓ 小图' : '小图' },
        { key: 'view-large', label: vm === 'large' ? '✓ 大图' : '大图' },
      ],
    });
  }
  return items;
}
