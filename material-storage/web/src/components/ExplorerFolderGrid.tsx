/**
 * ExplorerFolderGrid — 小图/大图视图下的置顶子文件夹卡片区(置于 AssetWaterfallList 上方)。
 * 方案出处:docs/qdev/2026-12-10-pc-project-explorer-and-folder-search.md §5.5 第 18 条后半。
 *
 * 布局:分组标题「文件夹(N)」+ 响应式等宽网格 —— small 模式 repeat(5, minmax(0,1fr)) 紧凑
 * 横向卡片(大图标+名+项数+敏感锁);large 模式 repeat(4, minmax(0,1fr)) 大卡片。
 * 文件夹卡片不需要缩略图(用图标,实心/空心规则与 FolderTree 对齐:subtree_file_count>0 实心)。
 * 交互与 ExplorerDetailTable 严格一致:左上角选中对勾徽标 / 单击勾选 / 双击进入 /
 * 右键回调父级统一菜单 / title 悬停看全名;键盘可达性(Enter/Space=单击)同 AssetWaterfallItem。
 * 职责边界:纯展示,选中集合由页面持有;文件区(瀑布流)归并行包,不在此感知。
 */
import { Check, Folder as FolderIcon, Lock } from 'lucide-react';
import { useState } from 'react';
import type { MouseEvent } from 'react';
import type { Folder } from '../api/types';

interface Props {
  /** 当前目录的直接子文件夹(页面派生;空数组渲染 null,由页面决定是否挂载)。 */
  folders: Folder[];
  /** 卡片规格:small→5 列紧凑卡片;large→4 列大卡片(与三视图模式联动)。 */
  mode: 'small' | 'large';
  /** 文件夹选中集(页面持有)。 */
  selectedFolderIds: string[];
  /** 单击/勾选切换文件夹选中(与详情表双选集同一回调)。 */
  onToggleFolder: (id: string) => void;
  /** 双击文件夹 → 进入该目录。 */
  onEnterFolder: (folderId: string) => void;
  /** 卡片右键(preventDefault + stopPropagation 后回调,页面统一弹出右键菜单)。 */
  onFolderContextMenu: (e: MouseEvent, folder: Folder) => void;
  /** 分组标题「文件夹(N)」显隐,缺省 true(与下方瀑布流的「文件(M)」标题对称)。 */
  showGroupTitle?: boolean;
}

export function ExplorerFolderGrid({
  folders, mode, selectedFolderIds, onToggleFolder, onEnterFolder, onFolderContextMenu,
  showGroupTitle = true,
}: Props) {
  if (folders.length === 0) return null;
  const cols = mode === 'small' ? 5 : 4;

  return (
    <div style={{ marginBottom: 16 }}>
      {showGroupTitle && (
        <div style={{
          display: 'flex', alignItems: 'center', gap: 6,
          marginBottom: 8,
          fontSize: 12, fontWeight: 500, color: 'var(--ms-ink-muted)',
          letterSpacing: '0.02em',
        }}>
          <FolderIcon size={13} strokeWidth={1.7} />
          <span>文件夹({folders.length})</span>
        </div>
      )}
      <div style={{
        display: 'grid',
        gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))`,
        gap: 12,
      }}>
        {folders.map(f => (
          <FolderCard
            key={f.id}
            folder={f}
            mode={mode}
            selected={selectedFolderIds.includes(f.id)}
            onToggle={onToggleFolder}
            onEnter={onEnterFolder}
            onContextMenu={onFolderContextMenu}
          />
        ))}
      </div>
    </div>
  );
}

// ─── 单卡片 ─────────────────────────────────────────────────────────────────

function FolderCard({
  folder, mode, selected, onToggle, onEnter, onContextMenu,
}: {
  folder: Folder;
  mode: 'small' | 'large';
  selected: boolean;
  onToggle: (id: string) => void;
  onEnter: (id: string) => void;
  onContextMenu: (e: MouseEvent, folder: Folder) => void;
}) {
  const [hover, setHover] = useState(false);
  const large = mode === 'large';
  // 实心/空心 + 颜色规则与 folderNodeTitle.tsx 对齐:subtree_file_count>0 实心深色,
  // 空夹空心灰;敏感夹恒 sensitive 色
  const hasFiles = (folder.subtree_file_count ?? 0) > 0;
  const iconColor = folder.is_sensitive
    ? 'var(--ms-sensitive)'
    : hasFiles ? 'var(--ms-ink)' : 'var(--ms-ink-muted)';
  const count = folder.subtree_file_count ?? 0;

  const handleClick = () => onToggle(folder.id);

  return (
    <div
      title={folder.name}
      role="button"
      tabIndex={0}
      onClick={handleClick}
      onDoubleClick={() => onEnter(folder.id)}
      onKeyDown={(e) => {
        // 键盘可达性(AssetWaterfallItem 同款):Enter/Space 与单击同语义,Space 防滚页
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          handleClick();
        }
      }}
      onContextMenu={(e) => {
        e.preventDefault();
        e.stopPropagation();
        onContextMenu(e, folder);
      }}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        position: 'relative',
        display: 'flex',
        alignItems: 'center',
        gap: large ? 14 : 10,
        padding: large ? '16px 16px' : '10px 12px',
        overflow: 'hidden',
        background: 'var(--ms-surface)',
        // 描边分层同 AssetWaterfallItem:选中 accent 2px + soft 环;hover 加深;平时 hairline
        border: selected ? '2px solid var(--ms-accent)'
          : hover ? '1px solid var(--ms-ink-subtle)'
          : '1px solid var(--ms-hairline)',
        borderRadius: 'var(--ms-radius-md)',
        boxShadow: selected ? '0 0 0 3px var(--ms-accent-soft)' : undefined,
        cursor: 'pointer',
        transition: 'border-color var(--ms-dur-fast) var(--ms-ease)',
      }}
    >
      {folder.is_sensitive && (
        // 敏感夹左侧 accent 竖条(folderNodeTitle 同视觉语言)
        <span aria-hidden style={{
          position: 'absolute', left: 0, top: 0, bottom: 0, width: 3,
          background: 'var(--ms-sensitive)',
        }} />
      )}
      {selected && (
        // 左上角选中对勾徽标(AssetWaterfallItem 同视觉)
        <span style={{
          position: 'absolute', top: 8, left: 8, zIndex: 2,
          width: 20, height: 20, borderRadius: '50%',
          background: 'var(--ms-accent)', color: 'var(--ms-surface)',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}>
          <Check size={12} strokeWidth={3} />
        </span>
      )}
      <FolderIcon
        size={large ? 36 : 26}
        strokeWidth={1.5}
        fill={hasFiles ? 'currentColor' : 'none'}
        style={{ color: iconColor, flexShrink: 0 }}
      />
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{
          fontSize: large ? 14 : 12.5,
          fontWeight: 500,
          color: 'var(--ms-ink)',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        }}>{folder.name}</div>
        <div style={{
          marginTop: 2,
          display: 'flex', alignItems: 'center', gap: 8,
          fontSize: 11, color: 'var(--ms-ink-muted)',
        }}>
          {count > 0 && <span className="ms-mono">{count} 项</span>}
          {folder.is_sensitive && (
            <span style={{
              display: 'inline-flex', alignItems: 'center', gap: 3,
              color: 'var(--ms-sensitive)',
            }}>
              <Lock size={10} strokeWidth={2.2} />
              敏感
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
