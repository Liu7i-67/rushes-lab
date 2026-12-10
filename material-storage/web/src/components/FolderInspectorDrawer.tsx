/**
 * FolderInspectorDrawer — PC 右侧按需滑出的属性/权限抽屉(width 400,替代原常驻 320px Sider)。
 * 方案出处:docs/qdev/2026-12-10-pc-project-explorer-and-folder-search.md §5.5 第 20 条。
 *
 * 双态内容:
 * - mode='asset':内嵌现有 AssetSummaryPanel(props 原样透传,完整保留预览/下载/下载源文件/
 *   分享/标签内联编辑/备注编辑/元信息)。
 * - mode='folder':文件夹详情头(名称/敏感锁/完整路径/minio_prefix/直属与子树文件数/权限 chips)
 *   + useFolder(targetFolder.id) 拉实时权限(get_folder 单条端点回填 my_can_*,列表端点不回填):
 *   敏感夹 → FolderInvitePanel;一级普通夹 → FolderGrantsPanel;多级子夹 → 「权限继承自父级目录」
 *   提示;三种形态下 folder admin 均显「生成申请链接」按钮(触发 RequestLinkCreateModal)。
 * 职责边界:只做展示与抽屉编排,数据请求一律走现有 hooks(useFolder);不改既有文件。
 */
import { Button, Drawer, Tooltip } from 'antd';
import { Folder as FolderIcon, Info, Link2, Lock } from 'lucide-react';
import { useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { AssetSummaryPanel } from './AssetSummaryPanel';
import { FolderInvitePanel } from './FolderInvitePanel';
import { FolderGrantsPanel } from './FolderGrantsPanel';
import { RequestLinkCreateModal } from './RequestLinkCreateModal';
import { useFolder } from '../api/hooks';
import type { Asset, Folder, Me } from '../api/types';

export interface FolderInspectorDrawerProps {
  open: boolean;
  onClose: () => void;
  /** 抽屉形态:文件详情(asset) / 文件夹属性与权限(folder)。 */
  mode: 'asset' | 'folder';
  /** 当前用户(FolderInvitePanel / FolderGrantsPanel 必填;AssetSummaryPanel 分享入口门控)。 */
  me?: Me;
  // ── asset 态(AssetSummaryPanel props 原样透传,契约与其 Props 一致) ──
  /** 选中文件集合(1=单选详情,N=多选统计;与 AssetSummaryPanel.selected 同形)。 */
  selectedAssets?: Asset[];
  /** 当前所在目录(AssetSummaryPanel.folder:下载门控 + 空选态自动切夹级面板)。 */
  currentFolder?: Folder;
  /** 页面持有的完整文件列表(透传给内嵌预览 Modal 的 ‹ n/N › 导航)。 */
  assetList?: Asset[];
  /** selected[0] 在 list 中的下标。 */
  assetListIndex?: number;
  /** 切张回调(与页面预览/详情 state 同源)。 */
  onAssetListIndexChange?: (i: number) => void;
  // ── folder 态 ──
  /** 目标文件夹(GET /folders 列表数据:计数齐全;my_can_* 由 useFolder 实时补齐)。 */
  targetFolder?: Folder | null;
  /** 完整路径名链(项目根 → 目标;页面面包屑同源派生,缺省时路径行回落 minio_prefix)。 */
  folderPathNames?: string[];
}

export function FolderInspectorDrawer({
  open, onClose, mode, me,
  selectedAssets, currentFolder, assetList, assetListIndex, onAssetListIndexChange,
  targetFolder, folderPathNames,
}: FolderInspectorDrawerProps) {
  // hooks 顶层无条件调用:folder 态且抽屉 open 时才拉实时权限(asset 态 folderId undefined
  // → useFolder enabled=false,零请求)
  const { data: liveFolder } = useFolder(
    mode === 'folder' && open ? (targetFolder?.id ?? undefined) : undefined,
  );
  const [linkOpen, setLinkOpen] = useState(false);

  // 合并策略:结构/计数取列表数据(get_folder 单条响应不回填 direct/subtree 计数,恒 0),
  // my_can_* / my_delete_grant 取实时单条(精确权限;未返回前回落列表行的 undefined)
  const mergedFolder = useMemo<Folder | null>(() => {
    if (!targetFolder) return null;
    if (!liveFolder) return targetFolder;
    return {
      ...targetFolder,
      my_can_view: liveFolder.my_can_view,
      my_can_download: liveFolder.my_can_download,
      my_can_upload: liveFolder.my_can_upload,
      my_can_admin: liveFolder.my_can_admin,
      my_delete_grant: liveFolder.my_delete_grant ?? targetFolder.my_delete_grant,
    };
  }, [targetFolder, liveFolder]);

  return (
    <Drawer
      open={open}
      onClose={onClose}
      placement="right"
      width={400}
      title={mode === 'folder' ? '文件夹属性与权限' : '文件详情'}
      styles={{ body: { padding: 0, overflowY: 'auto' } }}
    >
      {mode === 'folder' ? (
        mergedFolder && (
          <>
            <FolderDetailHeader folder={mergedFolder} pathNames={folderPathNames}
                                liveLoading={liveFolder === undefined}
                                onOpenLink={() => setLinkOpen(true)} />
            {/* 权限/成员管理区:三种形态按 §5.5 第 20 条分流 */}
            <FolderPermSection folder={mergedFolder} me={me} />
          </>
        )
      ) : (
        <AssetSummaryPanel
          selected={selectedAssets ?? []}
          me={me}
          folder={currentFolder}
          list={assetList}
          listIndex={assetListIndex}
          onListIndexChange={onAssetListIndexChange}
        />
      )}

      {/* #129 同款:folder admin 生成 folder 级申请链接(敏感夹 = sensitive_folder 类型) */}
      {mergedFolder && (
        <RequestLinkCreateModal
          open={linkOpen}
          onClose={() => setLinkOpen(false)}
          targetType={mergedFolder.is_sensitive ? 'sensitive_folder' : 'folder'}
          targetId={mergedFolder.id}
          targetName={mergedFolder.name}
        />
      )}
    </Drawer>
  );
}

// ─── folder 态:详情头 ──────────────────────────────────────────────────────

function FolderDetailHeader({
  folder, pathNames, liveLoading, onOpenLink,
}: {
  folder: Folder;
  pathNames?: string[];
  liveLoading: boolean;
  onOpenLink: () => void;
}) {
  return (
    <div style={{
      padding: '14px 20px 12px',
      borderBottom: '1px solid var(--ms-hairline-soft)',
    }}>
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 10 }}>
        <span style={{
          display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
          width: 32, height: 32, flexShrink: 0,
          background: 'var(--ms-hairline-soft)',
          borderRadius: 'var(--ms-radius-sm)',
          color: folder.is_sensitive ? 'var(--ms-sensitive)' : 'var(--ms-ink-subtle)',
        }}>
          <FolderIcon size={16} strokeWidth={1.7}
                      fill={(folder.subtree_file_count ?? 0) > 0 ? 'currentColor' : 'none'} />
        </span>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span style={{
              fontFamily: 'var(--ms-font-display)',
              fontSize: 15, fontWeight: 500, lineHeight: 1.3,
              color: 'var(--ms-ink)', wordBreak: 'break-word',
            }}>{folder.name}</span>
            {folder.is_sensitive && (
              <span title="敏感目录" style={{
                display: 'inline-flex', alignItems: 'center', gap: 4,
                padding: '2px 8px', flexShrink: 0,
                background: 'var(--ms-accent-soft)',
                color: 'var(--ms-accent)',
                borderRadius: 3,
                fontSize: 10.5, fontWeight: 500, letterSpacing: '0.02em',
              }}>
                <Lock size={10} strokeWidth={2.2} />
                SENSITIVE
              </span>
            )}
          </div>
          {/* 我的有效权限 chips(ProjectDetailPage MyFolderPerms 同款;实时权限未回时先空) */}
          <div style={{ marginTop: 6, minHeight: 20 }}>
            <PermChips folder={folder} />
            {liveLoading && (
              <span style={{ fontSize: 11.5, color: 'var(--ms-ink-subtle)' }}>权限加载中…</span>
            )}
          </div>
        </div>
      </div>

      <div style={{ marginTop: 8 }}>
        <MetaRow label="完整路径"
                 value={pathNames && pathNames.length > 0 ? pathNames.join(' / ') : folder.minio_prefix} />
        <MetaRow label="存储前缀" value={folder.minio_prefix} mono small breakAll />
        <MetaRow label="文件数"
                 value={`直属 ${folder.direct_file_count ?? 0} 个 · 子树共 ${folder.subtree_file_count ?? 0} 个`} />
        <MetaRow label="创建时间" value={new Date(folder.created_at).toLocaleString('zh-CN')} />
      </div>

      {/* #129:folder admin 才显「生成申请链接」(敏感夹/一级普通夹/多级子夹三形态一致) */}
      {folder.my_can_admin && (
        <div style={{ marginTop: 10 }}>
          <Tooltip title="生成申请链接,发给别人让他申请这个文件夹的临时下载权限">
            <Button size="small" icon={<Link2 size={13} strokeWidth={1.8} />}
                    onClick={onOpenLink}>
              生成申请链接
            </Button>
          </Tooltip>
        </div>
      )}
    </div>
  );
}

// ─── folder 态:权限/成员管理区(§5.5 第 20 条三形态分流)────────────────────

function FolderPermSection({ folder, me }: { folder: Folder; me?: Me }) {
  if (!me) {
    return <HintBox>登录信息加载中,暂时无法管理该目录的权限。</HintBox>;
  }
  // 敏感夹 → 邀请/移除成员(FolderInvitePanel 自带 members 拉取)
  if (folder.is_sensitive) {
    return <FolderInvitePanel folder={folder} me={me} />;
  }
  // 一级普通夹(parent_folder_id == null)→ 显式授权管理(FolderGrantsPanel)
  if (folder.parent_folder_id === null) {
    return <FolderGrantsPanel folder={folder} me={me} />;
  }
  // 多级子夹 → 权限不可在本层直接配置
  return (
    <HintBox
      icon={<Info size={15} strokeWidth={1.8} />}
      title="权限继承自父级目录"
    >
      该目录为多级子文件夹,访问权限继承自上一级目录;如需调整,请联系管理员在上层目录配置。
    </HintBox>
  );
}

function HintBox({ icon, title, children }: {
  icon?: ReactNode;
  title?: string;
  children: ReactNode;
}) {
  return (
    <div style={{
      margin: '20px 20px',
      padding: '14px 16px',
      display: 'flex', gap: 10, alignItems: 'flex-start',
      background: 'var(--ms-hairline-soft)',
      borderRadius: 'var(--ms-radius-md)',
      color: 'var(--ms-ink-muted)', fontSize: 12.5, lineHeight: 1.6,
    }}>
      {icon && <span style={{ flexShrink: 0, marginTop: 2, color: 'var(--ms-ink-subtle)' }}>{icon}</span>}
      <div style={{ minWidth: 0 }}>
        {title && (
          <div style={{ fontWeight: 500, color: 'var(--ms-ink)', marginBottom: 4 }}>{title}</div>
        )}
        {children}
      </div>
    </div>
  );
}

// ─── 局部子组件 ─────────────────────────────────────────────────────────────

/** 「我的有效权限」chips(ProjectDetailPage MyFolderPerms 私有组件同形复制,不可改动既有文件)。 */
function PermChips({ folder }: { folder: Folder }) {
  const perms = [
    folder.my_can_admin && { label: '管理', color: 'var(--ms-accent)', bg: 'var(--ms-accent-soft)' },
    folder.my_can_upload && { label: '上传', color: 'var(--ms-amber)', bg: '#FEF3E8' },
    folder.my_can_download && { label: '下载', color: 'var(--ms-emerald)', bg: 'var(--ms-emerald-soft)' },
    folder.my_can_view && !folder.my_can_download && !folder.my_can_upload
      && { label: '查看', color: 'var(--ms-ink-muted)', bg: 'var(--ms-hairline-soft)' },
  ].filter(Boolean) as { label: string; color: string; bg: string }[];

  if (perms.length === 0) return null;

  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
      <span style={{
        fontSize: 10, letterSpacing: '0.04em', color: 'var(--ms-ink-subtle)',
        fontFamily: 'var(--ms-font-mono)', marginRight: 2,
      }}>我:</span>
      {perms.map(p => (
        <span key={p.label} style={{
          padding: '1px 6px',
          background: p.bg, color: p.color,
          borderRadius: 3,
          fontSize: 10.5, fontWeight: 500, letterSpacing: '0.02em',
        }}>{p.label}</span>
      ))}
    </span>
  );
}

/** meta 行(AssetSummaryPanel MetaRow 同形简化版)。 */
function MetaRow({
  label, value, mono, small, breakAll,
}: {
  label: string;
  value: ReactNode;
  mono?: boolean;
  small?: boolean;
  breakAll?: boolean;
}) {
  return (
    <div style={{
      display: 'flex', alignItems: 'baseline',
      padding: '6px 0',
      gap: 12,
      borderBottom: '1px solid var(--ms-hairline-soft)',
    }}>
      <span style={{
        flexShrink: 0, width: 56,
        fontSize: 11, color: 'var(--ms-ink-subtle)',
      }}>{label}</span>
      <span style={{
        flex: 1, minWidth: 0,
        fontSize: small ? 11 : 12.5,
        color: 'var(--ms-ink)',
        fontFamily: mono ? 'var(--ms-font-mono)' : undefined,
        wordBreak: breakAll ? 'break-all' : undefined,
        overflow: breakAll ? undefined : 'hidden',
        textOverflow: breakAll ? undefined : 'ellipsis',
        whiteSpace: breakAll ? undefined : 'nowrap',
      }}>{value}</span>
    </div>
  );
}
