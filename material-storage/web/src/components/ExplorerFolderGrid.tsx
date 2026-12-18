/**
 * ExplorerFolderGrid — 小图/大图视图下的置顶子文件夹卡片区(置于 AssetWaterfallList 上方)。
 * 方案出处:docs/qdev/2026-12-10-pc-project-explorer-and-folder-search.md §5.5 第 18 条后半;
 * 列数本地配置出处:docs/qdev/2026-12-18-pc-view-grid-columns-config.md §5.4。
 *
 * 布局:分组标题「文件夹(N)」+ 响应式等宽网格 —— 列数跟随本地视图配置
 * (hooks/use-view-grid-columns:small 取 gridCols.small、large 取 gridCols.large,默认 5/2),
 * 并按列数三档密度自适应:≤6 列横向卡片(大图标+名+项数+敏感锁,与旧版像素一致),
 * 7-12 列居中竖排紧凑,13-20 列高密竖排(隐藏次级文字行,保留敏感色条与 title 悬停全名)。
 * 文件夹卡片不需要缩略图(用图标,实心/空心规则与 FolderTree 对齐:subtree_file_count>0 实心)。
 * 交互与 ExplorerDetailTable 严格一致:左上角选中对勾徽标 / 单击勾选 / 双击进入 /
 * 右键回调父级统一菜单 / title 悬停看全名;键盘可达性(Enter/Space=单击)同 AssetWaterfallItem。
 * 职责边界:纯展示,选中集合由页面持有;文件区(瀑布流)归并行包,不在此感知。
 */
import { Check, Folder as FolderIcon, Lock } from 'lucide-react';
import { useState } from 'react';
import type { CSSProperties, MouseEvent } from 'react';
import type { Folder } from '../api/types';
import { getGridDensity, useViewGridColumns } from '../hooks/use-view-grid-columns';
import type { GridDensity } from '../hooks/use-view-grid-columns';

interface Props {
  /** 当前目录的直接子文件夹(页面派生;空数组渲染 null,由页面决定是否挂载)。 */
  folders: Folder[];
  /** 卡片规格:与三视图模式联动,每行列数取本地视图配置(默认 small 5 / large 2)。 */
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
  // Hooks 顺序红线(方案 §6.1 第 1 条):必须先于 folders.length 早退无条件调用,
  // 否则切有/无子文件夹目录时 hooks 数量不一致直接崩页
  const [gridCols] = useViewGridColumns();
  if (folders.length === 0) return null;
  const cols = mode === 'small' ? gridCols.small : gridCols.large;
  const density = getGridDensity(cols);
  const gap = density === 'normal' ? 12 : density === 'compact' ? 8 : 6;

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
        gap,
      }}>
        {folders.map(f => (
          <FolderCard
            key={f.id}
            folder={f}
            mode={mode}
            density={density}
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

// ─── 密度三档布局参数(组件外只读查表,方案 §5.4) ─────────────────────────────
// normal(≤6 列)与旧版逐像素一致(保留 large 规格联动);compact(7-12 列)居中竖排
// 紧凑;dense(13-20 列)极致紧凑竖排并隐藏次级文字行(项数/敏感字样不渲染),
// 但保留左侧 3px 敏感色条与原生 title 悬停全名。
interface FolderCardLayout {
  readonly flexDirection: 'row' | 'column';
  readonly textAlign: 'center' | undefined;
  readonly padding: string;
  readonly gap: number;
  readonly borderRadius: string;
  readonly folderIconSize: number;
  /** 左上角选中对勾徽标:徽标直径 / 距左上偏移 / 内部 Check 图标尺寸 */
  readonly checkBadgeSize: number;
  readonly checkBadgeOffset: number;
  readonly checkIconSize: number;
  /** 名称块容器:横排 flex:1 伸缩;竖排 width:100% 定宽才能单行省略。 */
  readonly nameBoxStyle: CSSProperties;
  readonly nameFontSize: number;
  /** 规格要求竖排名称 width:100%(normal 档 undefined 保持现状)。 */
  readonly nameWidth: '100%' | undefined;
  readonly secondaryFontSize: number;
  readonly secondaryJustifyContent: 'flex-start' | 'center';
  /** dense 档 false:次级文字行(项数/敏感字样)不渲染。 */
  readonly showSecondary: boolean;
}

const CARD_LAYOUT_BY_DENSITY: Readonly<Record<GridDensity, (large: boolean) => FolderCardLayout>> = {
  normal: (large) => ({
    flexDirection: 'row',
    textAlign: undefined,
    padding: large ? '16px 16px' : '10px 12px',
    gap: large ? 14 : 10,
    borderRadius: 'var(--ms-radius-md)',
    folderIconSize: large ? 36 : 26,
    checkBadgeSize: 20,
    checkBadgeOffset: 8,
    checkIconSize: 12,
    nameBoxStyle: { flex: 1, minWidth: 0 },
    nameFontSize: large ? 14 : 12.5,
    nameWidth: undefined,
    secondaryFontSize: 11,
    secondaryJustifyContent: 'flex-start',
    showSecondary: true,
  }),
  compact: () => ({
    flexDirection: 'column',
    textAlign: 'center',
    padding: '8px 6px',
    gap: 4,
    borderRadius: 'var(--ms-radius-md)',
    folderIconSize: 22,
    checkBadgeSize: 16,
    checkBadgeOffset: 4,
    checkIconSize: 10,
    nameBoxStyle: { width: '100%', minWidth: 0 },
    nameFontSize: 11.5,
    nameWidth: '100%',
    secondaryFontSize: 10.5,
    secondaryJustifyContent: 'center',
    showSecondary: true,
  }),
  dense: () => ({
    flexDirection: 'column',
    textAlign: 'center',
    padding: '6px 4px',
    gap: 3,
    borderRadius: 'var(--ms-radius-sm)',
    folderIconSize: 18,
    checkBadgeSize: 14,
    checkBadgeOffset: 3,
    checkIconSize: 9,
    nameBoxStyle: { width: '100%', minWidth: 0 },
    nameFontSize: 11,
    nameWidth: '100%',
    secondaryFontSize: 10.5,
    secondaryJustifyContent: 'center',
    showSecondary: false,
  }),
};

// ─── 单卡片 ─────────────────────────────────────────────────────────────────

function FolderCard({
  folder, mode, density, selected, onToggle, onEnter, onContextMenu,
}: {
  folder: Folder;
  mode: 'small' | 'large';
  density: GridDensity;
  selected: boolean;
  onToggle: (id: string) => void;
  onEnter: (id: string) => void;
  onContextMenu: (e: MouseEvent, folder: Folder) => void;
}) {
  const [hover, setHover] = useState(false);
  const large = mode === 'large';
  const layout = CARD_LAYOUT_BY_DENSITY[density](large);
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
        flexDirection: layout.flexDirection,
        alignItems: 'center',
        textAlign: layout.textAlign,
        gap: layout.gap,
        padding: layout.padding,
        overflow: 'hidden',
        background: 'var(--ms-surface)',
        // 描边分层同 AssetWaterfallItem:选中 accent 2px + soft 环;hover 加深;平时 hairline
        border: selected ? '2px solid var(--ms-accent)'
          : hover ? '1px solid var(--ms-ink-subtle)'
          : '1px solid var(--ms-hairline)',
        borderRadius: layout.borderRadius,
        boxShadow: selected ? '0 0 0 3px var(--ms-accent-soft)' : undefined,
        cursor: 'pointer',
        transition: 'border-color var(--ms-dur-fast) var(--ms-ease)',
      }}
    >
      {folder.is_sensitive && (
        // 敏感夹左侧 accent 竖条(folderNodeTitle 同视觉语言;三档密度均保留)
        <span aria-hidden style={{
          position: 'absolute', left: 0, top: 0, bottom: 0, width: 3,
          background: 'var(--ms-sensitive)',
        }} />
      )}
      {selected && (
        // 左上角选中对勾徽标(AssetWaterfallItem 同视觉,尺寸随密度档位)
        <span style={{
          position: 'absolute', top: layout.checkBadgeOffset, left: layout.checkBadgeOffset,
          zIndex: 2,
          width: layout.checkBadgeSize, height: layout.checkBadgeSize, borderRadius: '50%',
          background: 'var(--ms-accent)', color: 'var(--ms-surface)',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}>
          <Check size={layout.checkIconSize} strokeWidth={3} />
        </span>
      )}
      <FolderIcon
        size={layout.folderIconSize}
        strokeWidth={1.5}
        fill={hasFiles ? 'currentColor' : 'none'}
        style={{ color: iconColor, flexShrink: 0 }}
      />
      <div style={layout.nameBoxStyle}>
        <div style={{
          width: layout.nameWidth,
          fontSize: layout.nameFontSize,
          fontWeight: 500,
          color: 'var(--ms-ink)',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        }}>{folder.name}</div>
        {layout.showSecondary && (
          <div style={{
            marginTop: 2,
            display: 'flex', alignItems: 'center',
            justifyContent: layout.secondaryJustifyContent,
            gap: 8,
            fontSize: layout.secondaryFontSize, color: 'var(--ms-ink-muted)',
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
        )}
      </div>
    </div>
  );
}
