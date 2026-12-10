/**
 * ProjectExplorerBreadcrumb — PC 项目详情页(网盘式单栏布局)顶部动态路径面包屑。
 * 方案出处:docs/qdev/2026-12-10-pc-project-explorer-and-folder-search.md §5.5 第 15 条。
 *
 * 职责边界(页面整合包的独立子件,不感知路由/请求/权限 API):
 *  - 路径构建:用 folders 扁平列表建 Map,从 activeFolderId 迭代沿 parent_folder_id
 *    向上回溯(visited 集合防环),反转得 [一级夹, …, 当前夹];全迭代,层深任意不爆栈。
 *  - 返回上一级:activeFolderId 非空时渲染左侧图标按钮(有父夹跳父夹,一级夹回项目根)。
 *  - 超长折叠:总段数(项目列表 + 项目名 + 各级文件夹)≤5 全量渲染;>5 折叠中间段为
 *    `...`,点击弹 AntD Dropdown 菜单按层级缩进列出全部被折叠目录,可点击直达任意层。
 *  - 右侧辅信息:处于文件夹内时展示 SENSITIVE 徽标 + 我的有效权限 chips
 *    (FolderPermChips 与 ProjectDetailPage 内联 MyFolderPerms 同款视觉,收敛为本文件
 *    可复用导出;不修改既有文件)。
 *  - 本组件不调任何 API;跳转一律走回调 props(浏览器前进/后退历史由页面侧 navigate 管理)。
 */
import { useMemo } from 'react';
import { Button, Dropdown, Tooltip } from 'antd';
import { ArrowLeft, Folder as FolderIcon, Lock } from 'lucide-react';
import type { CSSProperties, ReactNode } from 'react';
import type { Folder, Project } from '../api/types';

// ─── 路径构建(迭代 + visited 防环)──────────────────────────────────────────
/**
 * 从 folders 扁平列表回溯 activeFolderId 的祖先链,返回 [一级夹, …, 当前夹]。
 * parent 断链(祖先不在可见列表)或环引用时提前停止,绝不死循环。
 * 模块内私有(react-refresh only-export-components:组件文件不可再导出纯函数)。
 */
function buildFolderPath(folders: Folder[], activeFolderId: string | null): Folder[] {
  if (!activeFolderId) return [];
  const byId = new Map(folders.map((f) => [f.id, f]));
  const chain: Folder[] = [];
  const visited = new Set<string>();
  let cur = byId.get(activeFolderId);
  while (cur && !visited.has(cur.id)) {
    visited.add(cur.id);
    chain.push(cur);
    cur = cur.parent_folder_id ? byId.get(cur.parent_folder_id) : undefined;
  }
  return chain.reverse();
}

// ─── FolderPermChips —「我的有效权限」chips(纯展示)─────────────────────────
/** 与 ProjectDetailPage 内联 MyFolderPerms 同款视觉(管理/上传/下载/查看);列表端点
 *  不回填 my_can_* 时全 undefined → 渲染 null,零噪。 */
export interface FolderPermChipsProps {
  folder: Folder;
}

export function FolderPermChips({ folder }: FolderPermChipsProps) {
  const perms = [
    folder.my_can_admin && { label: '管理', color: 'var(--ms-accent)', bg: 'var(--ms-accent-soft)' },
    folder.my_can_upload && { label: '上传', color: 'var(--ms-amber)', bg: '#FEF3E8' },
    folder.my_can_download && { label: '下载', color: 'var(--ms-emerald)', bg: 'var(--ms-emerald-soft)' },
    folder.my_can_view && !folder.my_can_download && !folder.my_can_upload
      && { label: '查看', color: 'var(--ms-ink-muted)', bg: 'var(--ms-hairline-soft)' },
  ].filter(Boolean) as { label: string; color: string; bg: string }[];

  if (perms.length === 0) return null;

  return (
    <span style={{
      display: 'inline-flex', alignItems: 'center', gap: 3, flexShrink: 0,
    }}>
      <span style={{
        fontSize: 10, letterSpacing: '0.04em', color: 'var(--ms-ink-subtle)',
        fontFamily: 'var(--ms-font-mono)', marginRight: 2,
      }}>我:</span>
      {perms.map((p) => (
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

// ─── 组件 ──────────────────────────────────────────────────────────────────
export interface ProjectExplorerBreadcrumbProps {
  /** 当前项目(undefined = 尚未加载,项目段显示占位「—」)。*/
  project?: Project;
  /** 项目内全部可见文件夹扁平列表(GET /folders;路径回溯数据源)。*/
  folders: Folder[];
  /** 当前所在文件夹 id;null = 项目根目录(不渲染返回上一级,不显示单夹徽标/chips)。*/
  activeFolderId: string | null;
  /** 当前所在文件夹对象(activeFolderId 非空时由页面侧从 folders 查出;徽标/chips 消费)。*/
  activeFolder?: Folder;
  /** 返回项目根(/projects/:projectId;页面侧 push/replace 自理)。*/
  onNavigateRoot: () => void;
  /** 进入指定文件夹(任意层级,含折叠下拉直达)。*/
  onNavigateFolder: (folderId: string) => void;
}

/** 总段数(项目列表 + 项目名 + 文件夹链)超过该值时折叠中间段为 `...`。*/
const COLLAPSE_THRESHOLD_SEGMENTS = 5;
/** 折叠态固定可见的尾部文件夹段数(父级 + 当前级,保证「当前目录与父目录名称始终完整」)。*/
const KEEP_TAIL_FOLDERS = 2;

const BAR_STYLE: CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  gap: 8,
  padding: '10px 16px',
  borderBottom: '1px solid var(--ms-hairline-soft)',
  minHeight: 44,
};

function sepStyle(): CSSProperties {
  return { color: 'var(--ms-ink-subtle)', fontSize: 12, flexShrink: 0, userSelect: 'none' };
}

function clickableSegStyle(): CSSProperties {
  return {
    fontSize: 13,
    color: 'var(--ms-ink-muted)',
    cursor: 'pointer',
    whiteSpace: 'nowrap',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    flexShrink: 1,
    minWidth: 0,
    maxWidth: 220,
  };
}

function currentSegStyle(): CSSProperties {
  return {
    fontSize: 13,
    fontWeight: 500,
    color: 'var(--ms-ink)',
    whiteSpace: 'nowrap',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    flexShrink: 1,
    minWidth: 0,
    maxWidth: 260,
  };
}

function SensitiveBadge() {
  return (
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
  );
}

export function ProjectExplorerBreadcrumb({
  project, folders, activeFolderId, activeFolder, onNavigateRoot, onNavigateFolder,
}: ProjectExplorerBreadcrumbProps) {
  const chain = useMemo(
    () => buildFolderPath(folders, activeFolderId),
    [folders, activeFolderId],
  );
  const inFolder = activeFolderId != null;
  // 折叠判定:总段数 = 2(项目列表 + 项目名) + 链长;>5 → 折叠中间段,
  // 固定保留首段(级1)与尾段(父级 + 当前级)
  const collapsed = 2 + chain.length > COLLAPSE_THRESHOLD_SEGMENTS;
  const collapsedMiddle = collapsed ? chain.slice(1, chain.length - KEEP_TAIL_FOLDERS) : [];
  const hasParent = chain.length >= KEEP_TAIL_FOLDERS;

  const goBack = () => {
    if (hasParent) onNavigateFolder(chain[chain.length - KEEP_TAIL_FOLDERS].id);
    else onNavigateRoot();
  };

  // 折叠下拉:按层级缩进列出全部被折叠目录,点击直达
  const collapsedMenuItems = collapsedMiddle.map((f, i) => ({
    key: f.id,
    label: (
      <span style={{
        display: 'inline-flex', alignItems: 'center', gap: 6,
        paddingLeft: i * 14, maxWidth: 280,
        overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
      }}>
        <FolderIcon size={12} strokeWidth={1.8} style={{ flexShrink: 0, color: 'var(--ms-ink-subtle)' }} />
        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{f.name}</span>
      </span>
    ),
    title: f.name,
  }));

  const renderFolderSeg = (f: Folder, isCurrent: boolean): ReactNode => (
    <span
      key={f.id}
      title={f.name}
      style={isCurrent ? currentSegStyle() : clickableSegStyle()}
      onClick={isCurrent ? undefined : () => onNavigateFolder(f.id)}
    >
      {f.name}
    </span>
  );

  const nodes: ReactNode[] = [];
  let k = 0;
  const pushSep = () => { nodes.push(<span key={`sep-${k++}`} style={sepStyle()}>/</span>); };

  nodes.push(
    <span key="root-label" style={{
      fontSize: 13, color: 'var(--ms-ink-subtle)', flexShrink: 0, userSelect: 'none',
    }}>项目列表</span>,
  );
  pushSep();
  // 已在项目根(activeFolderId === null)时项目名即当前位置:渲染为纯文本不可点
  // (无 onClick / 无 pointer 手势,避免推一条相同 URL 的重复历史栈);文件夹内保持可点
  nodes.push(
    <span
      key="project"
      title={project?.name}
      style={inFolder ? clickableSegStyle() : currentSegStyle()}
      onClick={inFolder ? onNavigateRoot : undefined}
    >
      {project?.name ?? '—'}
    </span>,
  );

  if (chain.length > 0) {
    pushSep();
    nodes.push(renderFolderSeg(chain[0], chain.length === 1));
    if (collapsed) {
      pushSep();
      nodes.push(
        <Dropdown key="collapsed-dots" menu={{ items: collapsedMenuItems, onClick: ({ key }) => onNavigateFolder(key) }} trigger={['click']}>
          <span
            title="展开被折叠的中间目录"
            style={{
              ...clickableSegStyle(),
              flexShrink: 0,
              fontFamily: 'var(--ms-font-mono)',
              letterSpacing: '0.08em',
              padding: '0 4px',
            }}
          >
            ...
          </span>
        </Dropdown>,
      );
      pushSep();
      nodes.push(renderFolderSeg(chain[chain.length - KEEP_TAIL_FOLDERS], false));
      pushSep();
      nodes.push(renderFolderSeg(chain[chain.length - 1], true));
    } else {
      for (let i = 1; i < chain.length; i++) {
        pushSep();
        nodes.push(renderFolderSeg(chain[i], i === chain.length - 1));
      }
    }
  }

  return (
    <div style={BAR_STYLE}>
      {inFolder && (
        <Tooltip title="返回上一级">
          <Button
            type="text"
            size="small"
            aria-label="返回上一级"
            onClick={goBack}
            icon={<ArrowLeft size={15} strokeWidth={1.8} style={{ color: 'var(--ms-ink-muted)' }} />}
          />
        </Tooltip>
      )}
      <nav aria-label="目录路径" style={{
        display: 'flex', alignItems: 'center', gap: 8,
        flex: 1, minWidth: 0, overflow: 'hidden',
      }}>
        {nodes}
      </nav>
      {inFolder && activeFolder?.is_sensitive && <SensitiveBadge />}
      {inFolder && activeFolder && <FolderPermChips folder={activeFolder} />}
    </div>
  );
}
