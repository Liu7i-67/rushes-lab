/**
 * AppHeader — 品牌印记 + ⌘K 命令栏 + 用户头像。
 * 不用 antd Layout.Header / Menu,自由 flex layout 控制视觉密度。
 * compact(<1024)切移动壳层:只留 logo 方块 + 任务收件箱 + UserMenu;
 * nav chips / ⌘K 触发器 / 通知 Bell 不渲染(搜索走 TabBar,通知走 TabBar badge)。
 * hooks 全部置顶,分支只切 JSX(见 use-viewports 模块注释)。
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AutoComplete, Badge, Empty, Modal, Tag } from 'antd';
import { Bell, FileText, Folder, Search as SearchIcon, Inbox, Settings as SettingsIcon } from 'lucide-react';
import { TaskCenterDrawer } from './TaskCenterDrawer';
import { useMe, useNotificationsUnread, useProjects, useSearchAssets, useSearchFolders } from '../api/hooks';
import { UserMenu } from './UserMenu';
import { useCompactViewport } from '../lib/use-viewports';
import type { Me } from '../api/types';

interface Props { me: Me; }

export function AppHeader({ me }: Props) {
  const navigate = useNavigate();
  const [cmdOpen, setCmdOpen] = useState(false);
  const [taskOpen, setTaskOpen] = useState(false);
  // #153:通知未读 badge — 30s 轮询(useNotificationsUnread 内置 refetchInterval)
  const { data: unread } = useNotificationsUnread();
  const isMac = useMemo(
    () => typeof navigator !== 'undefined' && /Mac/.test(navigator.platform),
    [],
  );
  const compact = useCompactViewport();

  // ⌘K / Ctrl+K 全局
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setCmdOpen(true);
      }
      if (e.key === 'Escape') setCmdOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // ── compact 移动壳层:CommandPalette(PC ⌘K 专属)与 TaskCenterDrawer 挂载保持 ──
  if (compact) {
    return (
      <>
        <header
          style={{
            position: 'sticky',
            top: 0,
            zIndex: 'var(--ms-z-header)',
            display: 'flex',
            alignItems: 'center',
            gap: 'var(--ms-sp-sm)',
            padding: '10px 12px',
            background: 'rgba(255, 255, 255, 0.85)',
            backdropFilter: 'saturate(180%) blur(20px)',
            WebkitBackdropFilter: 'saturate(180%) blur(20px)',
            borderBottom: '1px solid var(--ms-hairline)',
            height: 56,
          }}
        >
          <Brand onClick={() => navigate('/')} hideWordmark />
          <div style={{ flex: 1 }} />
          <IconButton title="任务收件箱" onClick={() => setTaskOpen(true)}>
            <Inbox size={16} strokeWidth={1.8} />
          </IconButton>
          <UserMenu me={me} />
        </header>

        <CommandPalette open={cmdOpen} onClose={() => setCmdOpen(false)} />
        <TaskCenterDrawer open={taskOpen} onClose={() => setTaskOpen(false)} />
      </>
    );
  }

  return (
    <>
      <header
        style={{
          position: 'sticky',
          top: 0,
          zIndex: 50,
          display: 'flex',
          alignItems: 'center',
          gap: 'var(--ms-sp-lg)',
          padding: '10px 24px',
          background: 'rgba(255, 255, 255, 0.85)',
          backdropFilter: 'saturate(180%) blur(20px)',
          WebkitBackdropFilter: 'saturate(180%) blur(20px)',
          borderBottom: '1px solid var(--ms-hairline)',
          height: 56,
        }}
      >
        {/* ── 品牌印记 ───────────────────────────────────────── */}
        <Brand onClick={() => navigate('/')} />

        {/* ── 导航 chip(简化为按钮)──────────────────────── */}
        <nav style={{ display: 'flex', alignItems: 'center', gap: 2, marginLeft: 'var(--ms-sp-md)' }}>
          <NavChip to="/" label="项目" navigate={navigate} />
          <NavChip to="/approvals" label="审批" navigate={navigate} />
          <NavChip to="/my-permissions" label="我的权限" navigate={navigate} />
          {/* #150/W2b: 本地用户/组管理与审计 — 仅系统管理员可见
              (审计数据面 require_system_admin,入口此前全员可见点进去 403,收敛进本块) */}
          {me.is_system_admin && (
            <NavChip to="/admin/audit" label="审计" navigate={navigate} />
          )}
          {/* 用户模块组级授权开放(2026-11-15 方案 F5):「用户」chip 改弱门 — 系统管理员
              ∨ 被授权 user_manager 组成员可见(旧后端无字段回落 is_system_admin,照目录
              模板三态门先例);用户组/审计/权限模板等其余管理 chip 仍仅系统管理员 */}
          {(me.is_user_manager ?? me.is_system_admin) && (
            <NavChip to="/admin/users" label="用户" navigate={navigate} />
          )}
          {me.is_system_admin && (
            <>
              <NavChip to="/admin/groups" label="用户组" navigate={navigate} />
              {/* 权限模板(方案 §4.4)— 仅系统管理员可见 */}
              <NavChip to="/admin/grant-templates" label="权限模板" navigate={navigate} />
              {/* W3: 管理员备份任务观测 — 仅系统管理员可见 */}
              <NavChip to="/admin/baidu-tasks" label="备份任务" navigate={navigate} />
              {/* 风控模块: 登录风控 — 仅系统管理员可见 */}
              <NavChip to="/admin/risk" label="风控" navigate={navigate} />
              {/* MCP 素材服务(2026-10-30): 通道开关 / 配额 / 全量令牌 — 仅系统管理员可见 */}
              <NavChip to="/admin/mcp-settings" label="MCP 设置" navigate={navigate} />
            </>
          )}
          {/* 目录模板(folder-templates 方案 §3.3)— org admin / 系统管理员 / 持组 flag 成员可见;
              口径同 NewProjectModal 入口闸门,旧后端无字段回落 is_system_admin */}
          {(me.is_folder_template_manager ?? me.is_system_admin) && (
            <NavChip to="/admin/folder-templates" label="目录模板" navigate={navigate} />
          )}
          {/* 统计面板(2026-11-06 方案 §5.1)— 三态门:org admin / 系统管理员 / 持组
              stats_viewer flag 成员可见;原「使用统计」chip 自 admin 块迁入此区
              (使用统计页经由面板进入,子模块各自独立控权) */}
          {(me.is_stats_viewer ?? me.is_system_admin) && (
            <NavChip to="/admin/stats" label="统计" navigate={navigate} />
          )}
        </nav>

        <div style={{ flex: 1 }} />

        {/* ── ⌘K 命令栏触发器 ─────────────────────────────── */}
        <button
          onClick={() => setCmdOpen(true)}
          aria-label="搜索 / 命令"
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 8,
            height: 32,
            padding: '0 12px 0 10px',
            background: 'var(--ms-hairline-soft)',
            border: '1px solid var(--ms-hairline)',
            borderRadius: 'var(--ms-radius-md)',
            color: 'var(--ms-ink-muted)',
            fontSize: 12.5,
            fontFamily: 'inherit',
            cursor: 'pointer',
            minWidth: 220,
            transition: 'background var(--ms-dur-fast) var(--ms-ease)',
          }}
          onMouseEnter={e => (e.currentTarget.style.background = '#F0EEE9')}
          onMouseLeave={e => (e.currentTarget.style.background = 'var(--ms-hairline-soft)')}
        >
          <SearchIcon size={14} strokeWidth={1.8} />
          <span style={{ flex: 1, textAlign: 'left' }}>搜索项目 / 文件夹…</span>
          <kbd style={kbdStyle}>{isMac ? '⌘' : 'Ctrl'}</kbd>
          <kbd style={kbdStyle}>K</kbd>
        </button>

        {/* 任务收件箱(上传 / 下载进度)— #120 修:之前 onClick 漏接,改为接 TaskCenterDrawer */}
        <IconButton title="任务收件箱" onClick={() => setTaskOpen(true)}>
          <Inbox size={16} strokeWidth={1.8} />
        </IconButton>
        {/* #153 通知中心:Bell 真实化 — 未读 badge 轮询 + 跳通知列表页
            (#121 曾移除占位 Bell;当时无业务,现在接上应用内通知中心) */}
        <Badge count={unread ?? 0} size="small" offset={[-2, 2]}
               color="#C2410C" overflowCount={99}>
          <IconButton title="通知中心" onClick={() => navigate('/notifications')}>
            <Bell size={16} strokeWidth={1.8} />
          </IconButton>
        </Badge>

        {/* 账号设置 / 访问令牌(MCP 素材服务 D15) */}
        <IconButton title="设置" onClick={() => navigate('/settings')}>
          <SettingsIcon size={16} strokeWidth={1.8} />
        </IconButton>

        <UserMenu me={me} />
      </header>

      <CommandPalette open={cmdOpen} onClose={() => setCmdOpen(false)} />
      <TaskCenterDrawer open={taskOpen} onClose={() => setTaskOpen(false)} />
    </>
  );
}

// ─── 品牌印记 ───────────────────────────────────────────────────────────────
function Brand({ onClick, hideWordmark = false }: { onClick: () => void; hideWordmark?: boolean }) {
  return (
    <button
      onClick={onClick}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 10,
        background: 'transparent',
        border: 0,
        padding: 0,
        cursor: 'pointer',
        color: 'var(--ms-ink)',
      }}
    >
      {/* 几何方块作 logo — 三层叠加给档案感 */}
      <span style={{
        position: 'relative',
        display: 'inline-block',
        width: 22,
        height: 22,
      }}>
        <span style={layerStyle('var(--ms-ink)', 14, 14, 0, 0)} />
        <span style={layerStyle('var(--ms-accent)', 14, 14, 4, 4, 0.85)} />
        <span style={layerStyle('var(--ms-emerald)', 14, 14, 8, 8, 0.7)} />
      </span>
      {!hideWordmark && (
        <span
          style={{
            fontFamily: 'var(--ms-font-display)',
            fontWeight: 500,
            fontSize: 16,
            letterSpacing: '-0.01em',
          }}
        >
          material<span style={{ color: 'var(--ms-accent)' }}>·</span>storage
        </span>
      )}
    </button>
  );
}

function layerStyle(bg: string, w: number, h: number, x: number, y: number, op = 1): React.CSSProperties {
  return {
    position: 'absolute',
    left: x, top: y,
    width: w, height: h,
    background: bg,
    opacity: op,
    borderRadius: 2,
  };
}

// ─── 导航 chip ─────────────────────────────────────────────────────────────
function NavChip({ to, label, navigate }: {
  to: string; label: string; navigate: (p: string) => void;
}) {
  const active = typeof window !== 'undefined'
    && (to === '/' ? window.location.pathname === '/ms-static/web/' || window.location.pathname === '/ms-static/web'
                   : window.location.pathname.includes(to));
  return (
    <button
      onClick={() => navigate(to)}
      style={{
        height: 32,
        padding: '0 12px',
        background: active ? 'var(--ms-hairline-soft)' : 'transparent',
        border: 0,
        borderRadius: 'var(--ms-radius-md)',
        color: active ? 'var(--ms-ink)' : 'var(--ms-ink-muted)',
        fontSize: 13,
        fontFamily: 'inherit',
        fontWeight: active ? 500 : 400,
        cursor: 'pointer',
        transition: 'all var(--ms-dur-fast) var(--ms-ease)',
      }}
      onMouseEnter={e => {
        if (!active) e.currentTarget.style.color = 'var(--ms-ink)';
      }}
      onMouseLeave={e => {
        if (!active) e.currentTarget.style.color = 'var(--ms-ink-muted)';
      }}
    >
      {label}
    </button>
  );
}

function IconButton({ children, title, onClick }: { children: React.ReactNode; title: string; onClick?: () => void }) {
  return (
    <button
      title={title}
      aria-label={title}
      onClick={onClick}
      style={{
        width: 32, height: 32,
        display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
        background: 'transparent', border: 0, borderRadius: 'var(--ms-radius-md)',
        color: 'var(--ms-ink-muted)', cursor: 'pointer',
        transition: 'all var(--ms-dur-fast) var(--ms-ease)',
      }}
      onMouseEnter={e => {
        e.currentTarget.style.background = 'var(--ms-hairline-soft)';
        e.currentTarget.style.color = 'var(--ms-ink)';
      }}
      onMouseLeave={e => {
        e.currentTarget.style.background = 'transparent';
        e.currentTarget.style.color = 'var(--ms-ink-muted)';
      }}
    >
      {children}
    </button>
  );
}

const kbdStyle: React.CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  minWidth: 18,
  height: 18,
  padding: '0 4px',
  fontSize: 10.5,
  fontFamily: 'var(--ms-font-mono)',
  color: 'var(--ms-ink-muted)',
  background: 'var(--ms-canvas)',
  border: '1px solid var(--ms-hairline)',
  borderRadius: 3,
};

// ─── 命令栏 (⌘K) ──────────────────────────────────────────────────────────
function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate();
  const { data: projects } = useProjects();
  const { data: me } = useMe();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [q, setQ] = useState('');
  const [debounced, setDebounced] = useState('');

  useEffect(() => {
    // 打开时清空搜索词:有意的「open 翻转重置」;改 render 期重置/key 重挂载会改组件动态,豁免 cascading 警告
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (open) setQ('');
  }, [open]);

  // #151: 300ms 防抖,⌘K 里做盲搜
  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 300);
    return () => clearTimeout(t);
  }, [q]);
  const { data: searchHits } = useSearchAssets(debounced || null);
  // §5.6 第 23 条:文件夹命中(与文件搜索并行;q 空时 enabled=false 不发请求)
  const { data: folderHits } = useSearchFolders(debounced || null);

  const options = useMemo(() => {
    const opts: { value: string; label: React.ReactNode; key: string; action: () => void }[] = [];
    const term = q.trim().toLowerCase();

    // #151: 盲搜 — 输入即搜;命中文件一步直达 /search?focus= 单文件详情 Drawer,
    // 同时把完整结果列表留在背后供继续浏览(盲搜跳转定位方案 §3.2)
    if (debounced) {
      opts.push({
        key: 's-go',
        value: `搜索文件 ${debounced}`,
        label: (
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '4px 0' }}>
            <SearchIcon size={14} strokeWidth={1.8} style={{ color: 'var(--ms-accent)' }} />
            <span style={{ color: 'var(--ms-accent)' }}>搜全部文件夹与文件:「{debounced}」</span>
            <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--ms-ink-subtle)' }}>
              {(folderHits?.length ?? 0) + (searchHits?.length ?? 0) > 0
                ? `${folderHits?.length ?? 0} 夹 / ${searchHits?.length ?? 0} 文件`
                : '进入搜索页'}
            </span>
          </div>
        ),
        action: () => navigate(`/search?q=${encodeURIComponent(debounced)}`),
      });
      // §5.6 第 23 条:匹配文件夹置顶(最多 5 条),点击/回车直达项目内对应层级
      (folderHits ?? []).slice(0, 5).forEach(f => {
        // path_names 末位是自身;一级文件夹 slice(0,-1) 为空 → 只显示项目名(防悬挂「 / 」)
        const pathText = [f.project_name, ...f.path_names.slice(0, -1)].filter(Boolean).join(' / ');
        opts.push({
          key: `f-${f.id}`,
          value: `文件夹 ${f.name}`,
          label: (
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '4px 0' }}>
              <Folder size={13} strokeWidth={1.6}
                      style={{ color: f.is_sensitive ? 'var(--ms-accent)' : 'var(--ms-ink-subtle)', flexShrink: 0 }} />
              <span style={{
                flexShrink: 0, maxWidth: 180,
                color: f.is_sensitive ? 'var(--ms-accent)' : 'var(--ms-ink)',
                overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
              }}>{f.name}</span>
              <span style={{
                flex: 1, minWidth: 0, fontSize: 11, color: 'var(--ms-ink-subtle)', textAlign: 'right',
                overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
              }}>{pathText}</span>
            </div>
          ),
          action: () => navigate(`/projects/${f.project_id}/folders/${f.id}`),
        });
      });
      (searchHits ?? []).slice(0, 6).forEach(r => {
        opts.push({
          key: `s-${r.id}`,
          value: `文件 ${r.filename}`,
          label: (
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '4px 0' }}>
              <FileText size={13} strokeWidth={1.6} style={{ color: 'var(--ms-ink-subtle)' }} />
              <span style={{ flex: 1, color: 'var(--ms-ink)', overflow: 'hidden',
                             textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{r.filename}</span>
              <span style={{ fontSize: 11, color: 'var(--ms-ink-subtle)' }}>{r.folder_name}</span>
              {r.user_labels.slice(0, 2).map(l => (
                <Tag key={l} style={{ fontSize: 10, marginInlineEnd: 0, lineHeight: '16px' }}>{l}</Tag>
              ))}
            </div>
          ),
          action: () => navigate(`/search?q=${encodeURIComponent(debounced)}&focus=${r.id}`),
        });
      });
    }


    (projects || []).forEach(p => {
      if (!term || p.name.toLowerCase().includes(term) || p.code.toLowerCase().includes(term)) {
        opts.push({
          key: `p-${p.id}`,
          value: `项目 ${p.name}`,
          label: (
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '4px 0' }}>
              <span style={{
                width: 4, height: 16, borderRadius: 2,
                background: p.visibility === 'public' ? 'var(--ms-vis-public)'
                          : p.visibility === 'stealth' ? 'var(--ms-vis-stealth)'
                          : 'var(--ms-vis-private)',
              }} />
              <span style={{ flex: 1, color: 'var(--ms-ink)' }}>{p.name}</span>
              <span style={{ fontSize: 11, color: 'var(--ms-ink-subtle)',
                             fontFamily: 'var(--ms-font-mono)' }}>{p.code}</span>
            </div>
          ),
          action: () => navigate(`/projects/${p.id}`),
        });
      }
    });

    // 内置 actions
    const acts = [
      { kw: '审批 approvals', label: '前往·审批', go: () => navigate('/approvals') },
      { kw: '权限 permissions my', label: '前往·我的权限', go: () => navigate('/my-permissions') },
      { kw: '项目 projects', label: '前往·项目列表', go: () => navigate('/') },
    ];
    acts.forEach((a, i) => {
      if (!term || a.kw.includes(term) || a.label.includes(term)) {
        opts.push({
          key: `a-${i}`,
          value: a.label,
          label: <span style={{ color: 'var(--ms-ink-muted)' }}>↗ {a.label}</span>,
          action: a.go,
        });
      }
    });

    return opts;
  }, [projects, q, navigate, debounced, searchHits, folderHits]);

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      closable={false}
      width={560}
      destroyOnClose
      styles={{
        body: { padding: 0 },
        mask: { backdropFilter: 'blur(4px)' },
      }}
      className="ms-cmd-modal"
      afterOpenChange={(o) => { if (o) inputRef.current?.focus(); }}
    >
      <div style={{
        padding: '14px 18px',
        borderBottom: '1px solid var(--ms-hairline)',
        display: 'flex', alignItems: 'center', gap: 12,
      }}>
        <SearchIcon size={16} strokeWidth={1.8} style={{ color: 'var(--ms-ink-muted)' }} />
        <AutoComplete
          // eslint-disable-next-line @typescript-eslint/no-explicit-any
          ref={inputRef as any}
          value={q}
          onChange={setQ}
          options={options.map(o => ({ value: o.value, label: o.label, key: o.key }))}
          onSelect={(_, option) => {
            // 反查按 opt.key 匹配(方案 §3.2 存量缺陷修复):文件项 value =
            // 「文件 文件名」,同名文件多条时撞串,按 value 回车永远命中第一条
            const opt = options.find(o => o.key === option.key);
            opt?.action();
            onClose();
          }}
          style={{ width: '100%' }}
          variant="borderless"
          placeholder="搜项目、文件夹,或键入命令…"
          allowClear={false}
          dropdownStyle={{ display: 'none' }}   // 让我们用下方自定义 list
        />
      </div>

      <div style={{
        maxHeight: 400,
        overflow: 'auto',
        padding: 6,
      }}>
        {options.length === 0 ? (
          <div style={{ padding: '32px 16px' }}>
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
                   description={<span style={{ color: 'var(--ms-ink-subtle)' }}>没找到匹配项</span>} />
          </div>
        ) : (
          options.map(opt => (
            <div
              key={opt.key}
              onClick={() => { opt.action(); onClose(); }}
              style={{
                padding: '10px 12px',
                cursor: 'pointer',
                borderRadius: 'var(--ms-radius-sm)',
                transition: 'background var(--ms-dur-fast) var(--ms-ease)',
              }}
              onMouseEnter={e => (e.currentTarget.style.background = 'var(--ms-hairline-soft)')}
              onMouseLeave={e => (e.currentTarget.style.background = 'transparent')}
            >
              {opt.label}
            </div>
          ))
        )}
      </div>

      <div style={{
        padding: '8px 14px',
        borderTop: '1px solid var(--ms-hairline)',
        background: 'var(--ms-canvas)',
        display: 'flex', alignItems: 'center', gap: 8,
        fontSize: 11, color: 'var(--ms-ink-subtle)',
      }}>
        <span>登录身份</span>
        <span style={{ fontFamily: 'var(--ms-font-mono)' }}>{me?.name}</span>
        <span style={{ marginLeft: 'auto' }}>
          <kbd style={kbdStyle}>↑</kbd> <kbd style={kbdStyle}>↓</kbd> 选择,
          <kbd style={{ ...kbdStyle, marginLeft: 4 }}>↵</kbd> 打开,
          <kbd style={{ ...kbdStyle, marginLeft: 4 }}>Esc</kbd> 关闭
        </span>
      </div>
    </Modal>
  );
}
