/**
 * /admin/users — 本地用户管理(#150 数据源本地化)。
 * 系统 admin 创建本地账号(临时密码 + must_change_password)、停用/启用、重置密码、
 * 解锁登录锁定(W1:连续登录失败触发 Redis user 锁,列表 login_locked 实时反映 user 维度)。
 * backend 对目录接口 enforce system admin;前端仅做体验提示。
 * 管理后台优化:新建用户可选用户组(F3.1)、行内编辑姓名/邮箱/用户组(F4.1)、
 * 服务端分页 + 总数(F5.2)。
 * 用户模块组级授权开放(2026-11-15 方案 F2/F5/F7-F10):页内 gate 改弱门
 * (is_user_manager ?? is_system_admin);行卡片显示「创建人」(created_by_name);
 * 被授权非管理员仅见自己创建的用户(后端过滤)、行内仅保留「重置密码」
 * (编辑/停用/启用/解锁仍管理员专属,后端 403 兜底)、新建用户的组选项 =
 * me.user_create_groups(授权目标组);管理员路径完全不变。
 * §12 增量(2026-11-16 ②):管理员建号组多选与编辑用户组多选换 GroupSearchSelect
 * (服务端检索防抖,修复「组超 50 条后搜不到」);被授权非管理员的建号组选项仍走
 * me.user_create_groups 静态集合,不动。
 * §13 增量(2026-11-16 ③):非管理员可停用/编辑自建用户 — 行内「编辑 / 停用(启用)」
 * 对非管理员放开(后端守门 = 弱门 ∧ created_by==自己;非 admin 行列表本就只含自建),
 * 仅「解锁」仍 admin-only;EditUserModal 组选项非 admin 改走 me.user_create_groups
 * 静态集合(GroupSearchSelect 打的 /admin/directory/groups 对非 admin 403),
 * 回显/全量同步提交体不变。
 * 建号自动绑定手机号增量(2026-11-25 方案 F6/F7):EditUserModal 增「绑定手机号」
 * 只读回显(detail.phone,完整号明文不脱敏 D1,未绑显示「—」);CreateUserModal
 * 登录名 extra 增自动绑定提示(新建弹窗不出现手机号输入项,D7)。
 */
import {
  Alert, App, Button, Empty, Form, Input, Modal, Pagination, Popconfirm, Select, Skeleton, Tooltip,
} from 'antd';
import { KeyRound, LockOpen, Pencil, Power, RotateCcw, UserCheck, UserPlus } from 'lucide-react';
import { useState } from 'react';
import dayjs from 'dayjs';
import { useMe, useCreateUser, useUpdateUser, useDirectoryUserDetail,
         useDisableUser, useEnableUser, useDirectoryUsers, useResetUserPassword, useUnlockUser,
         USERS_PAGE_SIZE } from '../api/hooks';
import { errorMessage } from '../api/client';
import { copyToClipboard } from '../utils/copy';
import { useCompactViewport } from '../lib/use-viewports';
import type { DirectoryUser, DirectoryUserCreateOut, DirectoryUserUpdateIn } from '../api/types';
import { GroupSearchSelect } from '../components/GroupSearchSelect';
import { UserPicker } from '../components/UserPicker';
// 成员认领(2026-12-07 方案 §4.2.2):弹窗逻辑独立成组件,主页面只放入口按钮(防膨胀)
import { ClaimMemberModal } from '../components/ClaimMemberModal';

export default function AdminUsersPage() {
  const { data: me } = useMe();
  const [q, setQ] = useState('');
  const [isActive, setIsActive] = useState<boolean | undefined>(undefined);
  // F5.2: 服务端分页(pageSize 20;q/is_active 筛选变化重置回第 1 页)
  const [page, setPage] = useState(1);
  const { data, isLoading } = useDirectoryUsers({
    q, is_active: isActive, limit: USERS_PAGE_SIZE, offset: (page - 1) * USERS_PAGE_SIZE,
  });
  const handleQ = (v: string) => { setQ(v); setPage(1); };
  const handleIsActive = (v: boolean | undefined) => { setIsActive(v); setPage(1); };
  // §13(2026-11-16 ③):编辑/停用/启用对非管理员放开(行列表对非 admin 只含自建,
  // 后端按 created_by==自己 兜底);仅「解锁」仍 admin-only。
  // me 未加载期间 isSystemAdmin 按管理员渲染(与下方 gate 同口径),数据权限由后端过滤兜底
  const isSystemAdmin = me?.is_system_admin ?? true;

  // F5: 页内 gate 改弱门 — 系统管理员 ∨ 被授权组成员(旧后端无字段回落 is_system_admin,
  // 照目录模板三态门先例);未授权者不出现 403 死页
  if (me && !(me.is_user_manager ?? me.is_system_admin)) {
    return (
      <div className="ms-enter" style={{ maxWidth: 520 }}>
        <Alert
          type="warning" showIcon
          message="没有用户模块访问权限"
          description="用户模块已开放给被授权的用户组;如需访问,请联系系统管理员为所在用户组开通授权。"
        />
      </div>
    );
  }

  return (
    <div className="ms-enter">
      <UsersHeader />
      <FilterBar q={q} setQ={handleQ} isActive={isActive} setIsActive={handleIsActive}
                 total={data?.total} />
      {isLoading ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {[0, 1, 2].map(i => (
            <div key={i} style={{
              padding: '16px 20px', background: 'var(--ms-surface)',
              border: '1px solid var(--ms-hairline)', borderRadius: 'var(--ms-radius-md)',
            }}>
              <Skeleton active title={{ width: '40%' }} paragraph={{ rows: 1 }} />
            </div>
          ))}
        </div>
      ) : !data || data.items.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
               description={<span style={{ color: 'var(--ms-ink-subtle)' }}>无用户</span>}
               style={{ marginTop: 60 }} />
      ) : (
        <div className="ms-enter-stagger"
             style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {data.items.map(u => <UserRow key={u.id} user={u} canUnlock={isSystemAdmin} />)}
        </div>
      )}
      {data && data.total > USERS_PAGE_SIZE && (
        <div style={{ marginTop: 16, display: 'flex', justifyContent: 'flex-end' }}>
          <Pagination
            current={page}
            pageSize={USERS_PAGE_SIZE}
            total={data.total}
            showSizeChanger={false}
            showTotal={(t) => `共 ${t} 名用户`}
            onChange={setPage}
          />
        </div>
      )}
    </div>
  );
}

function UsersHeader() {
  const [open, setOpen] = useState(false);
  // 成员认领(2026-12-07 方案 F1):与「新建用户」并列的次按钮;共享页面级弱门
  // (is_user_manager ?? is_system_admin,D4 已拍板系统管理员也展示)。页面 gate 已挡
  // 无权限者,这里按 me 再精确一次(me 未加载期间不显示,避免无权限者闪现入口)。
  const { data: me } = useMe();
  const [claimOpen, setClaimOpen] = useState(false);
  const canClaim = me ? (me.is_user_manager ?? me.is_system_admin) : false;
  return (
    <div style={{
      display: 'flex', alignItems: 'baseline', justifyContent: 'space-between',
      gap: 24, marginBottom: 'var(--ms-sp-xl)',
    }}>
      <div>
        <h1 style={{
          margin: 0, fontFamily: 'var(--ms-font-display)',
          fontSize: 32, fontWeight: 500, letterSpacing: '-0.02em',
          color: 'var(--ms-ink)', lineHeight: 1.1,
        }}>用户</h1>
        <p style={{ margin: '8px 0 0', fontSize: 13, color: 'var(--ms-ink-muted)' }}>
          本地账号(ADR-0007)创建 / 停用 / 重置密码 — 停用立即撤销全部权限并禁止登录
        </p>
      </div>
      <div style={{ display: 'flex', gap: 8, flexShrink: 0 }}>
        {/* 认领成员:次按钮(default),条件挂载 — 关闭即卸载,搜索框与结果随开随清 */}
        {canClaim && (
          <Button icon={<UserCheck size={14} strokeWidth={2} />}
                  onClick={() => setClaimOpen(true)}>
            认领成员
          </Button>
        )}
        <Button type="primary" icon={<UserPlus size={14} strokeWidth={2} />}
                onClick={() => setOpen(true)}>
          新建用户
        </Button>
      </div>
      <CreateUserModal open={open} onClose={() => setOpen(false)} />
      {claimOpen && <ClaimMemberModal onClose={() => setClaimOpen(false)} />}
    </div>
  );
}

function FilterBar({ q, setQ, isActive, setIsActive, total }: {
  q: string; setQ: (v: string) => void;
  isActive: boolean | undefined; setIsActive: (v: boolean | undefined) => void;
  total?: number;
}) {
  const compact = useCompactViewport();
  return (
    <div style={{ display: 'flex', gap: 12, marginBottom: 16, flexWrap: 'wrap', alignItems: 'center' }}>
      <Input.Search
        value={q}
        onChange={e => setQ(e.target.value)}
        onSearch={v => setQ(v.trim())}
        allowClear placeholder="搜用户名 / 姓名 / 邮箱…"
        style={compact ? { flex: 1, minWidth: 0 } : { width: 260 }} />
      <Select
        value={isActive === undefined ? '' : isActive}
        onChange={(v) => setIsActive(v === '' ? undefined : v as boolean)}
        style={compact ? { flex: 1, minWidth: 0 } : { width: 120 }}
        options={[
          { value: '', label: '全部状态' },
          { value: true, label: '启用' },
          { value: false, label: '停用' },
        ]} />
      {/* F5.2: 列表头部总数 */}
      {total !== undefined && (
        <span style={{ marginLeft: 'auto', fontSize: 12.5, color: 'var(--ms-ink-muted)' }}>
          共 <span className="ms-mono" style={{ color: 'var(--ms-ink)' }}>{total}</span> 名用户
        </span>
      )}
    </div>
  );
}

// §13(2026-11-16 ③):权限拆两档 — 编辑/停用/启用对任何能进入本页者(弱门)放开
// (非 admin 的行列表由后端过滤为自建,越权由 403/404 兜底),仅「解锁」仍系统 admin。
function UserRow({ user, canUnlock }: { user: DirectoryUser; canUnlock: boolean }) {
  const { message } = App.useApp();
  const disable = useDisableUser();
  const enable = useEnableUser();
  const reset = useResetUserPassword();
  // W1: 解锁登录锁定(仅 login_locked 行渲染入口)
  const unlock = useUnlockUser();
  const [pw, setPw] = useState<string | null>(null);
  // F4.1: 编辑姓名 / 邮箱 / 所属用户组
  const [editOpen, setEditOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const compact = useCompactViewport();

  const doDisable = async () => {
    setBusy(true);
    try {
      await disable.mutateAsync(user.id);
      message.success(`已停用 ${user.name} — 其全部权限 tuple 已撤销`);
    } catch (e) {
      message.error(errorMessage(e, '停用失败'));
    } finally { setBusy(false); }
  };
  const doEnable = async () => {
    setBusy(true);
    try {
      await enable.mutateAsync(user.id);
      message.success(`已重新启用 ${user.name}`);
    } catch (e) {
      message.error(errorMessage(e, '启用失败'));
    } finally { setBusy(false); }
  };
  const doReset = async () => {
    setBusy(true);
    try {
      const out = await reset.mutateAsync(user.id);
      setPw(out.temporary_password);
    } catch (e) {
      message.error(errorMessage(e, '重置失败'));
    } finally { setBusy(false); }
  };
  // W1: 解锁成功后 useUnlockUser 已 invalidate 列表,pill 随新 login_locked 刷新
  const doUnlock = async () => {
    setBusy(true);
    try {
      const out = await unlock.mutateAsync(user.id);
      message.success(out.was_locked
        ? `已解锁 ${user.name}(清 ${out.cleared_user_forms.length} 个登录名形态 / ${out.cleared_ips.length} 个 IP 锁)`
        : `${user.name} 当前无用户名维度登录锁,已顺手清理失败计数`);
    } catch (e) {
      message.error(errorMessage(e, '解锁失败'));
    } finally { setBusy(false); }
  };

  return (
    <div style={{
      display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap',
      padding: '12px 16px', background: 'var(--ms-surface)',
      border: '1px solid var(--ms-hairline)', borderRadius: 'var(--ms-radius-md)',
    }}>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 13, fontWeight: 500, color: 'var(--ms-ink)' }}>{user.name}</span>
          <StatusPill active={user.is_active} mustChange={user.must_change_password}
                      loginLocked={user.login_locked} />
          {!user.is_active && user.resigned_at && (
            <Tooltip title={`停用于 ${dayjs(user.resigned_at).format('YYYY-MM-DD HH:mm')}`}>
              <span style={{ fontSize: 11, color: 'var(--ms-ink-subtle)' }}>已停用</span>
            </Tooltip>
          )}
        </div>
        <div style={{
          marginTop: 3, fontSize: 11.5, color: 'var(--ms-ink-muted)',
          fontFamily: 'var(--ms-font-mono)',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        }}>
          {user.username || '—'}{user.email ? ` · ${user.email}` : ''}
        </div>
      </div>
      {/* compact: 日期占满一整行,操作按钮换行到下一行 */}
      <span style={{
        fontSize: 11.5, color: 'var(--ms-ink-subtle)', whiteSpace: 'nowrap',
        flexBasis: compact ? '100%' : undefined,
      }}>
        创建于 {dayjs(user.created_at).format('YYYY-MM-DD')}
        {/* 用户模块组级授权开放(2026-11-15 方案 F2):账号创建人;无来源(NULL)显示「—」 */}
        {` · 创建人 ${user.created_by_name ?? '—'}`}
      </span>
      <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
        {/* §13(2026-11-16 ③):编辑/停用/启用对非管理员放开(仅操作自建行,后端
            PATCH/disable/enable 按 弱门 ∧ created_by==自己 守门);停用/启用确认弹层
            与成功提示照旧(D10:启用随停出对称开放,否则非管理员停用后无人可恢复) */}
        <Button size="small" icon={<Pencil size={12} strokeWidth={2} />}
                onClick={() => setEditOpen(true)}>
          编辑
        </Button>
        {user.is_active ? (
          <Button size="small" danger icon={<Power size={12} strokeWidth={2} />}
                  loading={busy} onClick={doDisable}>
            停用
          </Button>
        ) : (
          <Button size="small" icon={<Power size={12} strokeWidth={2} />}
                  loading={busy} onClick={doEnable}>
            启用
          </Button>
        )}
        <Button size="small" icon={<RotateCcw size={12} strokeWidth={2} />}
                loading={busy} onClick={doReset}>
          重置密码
        </Button>
        {/* W1: 解锁 — 仅登录锁定行渲染(Popconfirm 二次确认;同 AdminGroupsPage 删除先例)。
            §13/D12: 解锁仍 admin-only(未在开放需求内,后端对 unlock 强制 403 兜底) */}
        {canUnlock && user.login_locked && (
          <Popconfirm
            title={`解锁 ${user.name} 的登录锁定?`}
            description="清除用户名维度锁定与失败计数,并连带清近 24h 失败 IP 的锁;完成后即可重新登录。"
            okText="解锁" cancelText="取消"
            onConfirm={doUnlock}
          >
            <Button size="small" icon={<LockOpen size={12} strokeWidth={2} />}
                    loading={busy}>
              解锁
            </Button>
          </Popconfirm>
        )}
      </div>
      <TempPasswordModal open={!!pw} password={pw} onClose={() => setPw(null)} />
      {/* F4.1: 条件挂载 — 打开才发详情请求(编辑弹窗挂每行,常挂会 N 倍请求) */}
      {editOpen && <EditUserModal user={user} onClose={() => setEditOpen(false)} />}
    </div>
  );
}

function StatusPill({ active, mustChange, loginLocked }: {
  active: boolean; mustChange: boolean; loginLocked?: boolean;
}) {
  return (
    <>
      <span style={{
        fontFamily: 'var(--ms-font-mono)', fontSize: 10.5,
        fontWeight: 500, padding: '1px 7px', borderRadius: 3,
        color: active ? 'var(--ms-emerald)' : 'var(--ms-crimson)',
        background: active ? 'var(--ms-emerald)14' : 'var(--ms-crimson)14',
      }}>
        {active ? '启用' : '停用'}
      </span>
      {mustChange && (
        <span style={{
          fontFamily: 'var(--ms-font-mono)', fontSize: 10.5,
          fontWeight: 500, padding: '1px 7px', borderRadius: 3,
          color: 'var(--ms-amber)', background: 'var(--ms-amber)14',
        }}>
          待改密
        </span>
      )}
      {/* W1: 登录已锁定 — 只反映 user 维度(IP 维度锁不在此列,命中时登录仍 429),
          tooltip 明示口径;可用行内「解锁」立即清除 */}
      {loginLocked && (
        <Tooltip title="连续登录失败触发锁定(用户名维度;IP 维度锁不在此列)。可用「解锁」立即清除。">
          <span style={{
            fontFamily: 'var(--ms-font-mono)', fontSize: 10.5,
            fontWeight: 500, padding: '1px 7px', borderRadius: 3,
            color: 'var(--ms-crimson)', background: 'var(--ms-crimson)14',
          }}>
            登录已锁定
          </span>
        </Tooltip>
      )}
    </>
  );
}

// ─── 新建用户 ───────────────────────────────────────────────────────────────
function CreateUserModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const create = useCreateUser();
  const [form] = Form.useForm();
  const { message } = App.useApp();
  const [created, setCreated] = useState<DirectoryUserCreateOut | null>(null);
  // F7(2026-11-15 用户模块组级授权开放):非管理员(被授权组成员)建号的组选项 =
  // me.user_create_groups(授权目标组);不再调 useDirectoryGroups(组接口仍仅系统
  // 管理员,管理员路径不变)。me 未加载期间按管理员渲染(与页内 gate 同口径)。
  const { data: me } = useMe();
  const isDelegated = !!me && me.is_system_admin === false;
  // §11(2026-11-15 用户模块组级授权开放,增量 2026-11-16):「姓名」预填 =
  // 当前操作者姓名去末段的前缀(来源=me.name 而非 username:组长姓名格式
  // 一般为「xxx部_yy组_zz」,取前缀后新号与操作者同部门/组)。含 `_` →
  // slice(0, lastIndexOf('_')+1)(`素材部_一组_张三`→`素材部_一组_`);
  // 不含 `_` → 空串(与现状一致)。用户可改可清,空仍走必填校验,提交逻辑零改动。
  const namePrefix = me?.name && me.name.includes('_')
    ? me.name.slice(0, me.name.lastIndexOf('_') + 1)
    : '';

  const submit = async () => {
    try {
      const v = await form.validateFields();
      const out = await create.mutateAsync({
        username: v.username.trim(),
        name: v.name.trim(),
        email: v.email?.trim() || undefined,
        group_ids: (v.group_ids ?? []) as string[],
      });
      setCreated(out);
      message.success(`用户 "${out.name}" 已创建`);
      onClose();
      form.resetFields();
    } catch (e) {
      if ((e as { errorFields?: unknown }).errorFields) return;
      message.error(errorMessage(e, '创建失败'));
    }
  };

  return (
    <>
      <Modal title="新建本地用户" open={open} onCancel={onClose} destroyOnClose
             confirmLoading={create.isPending} onOk={submit} okText="创建">
        {/* §11:destroyOnClose 每次打开重新挂载 Form,initialValues 即「每次新增触发一次」的预填 */}
        <Form form={form} layout="vertical" initialValues={{ name: namePrefix }}>
          <Form.Item name="username" label="登录名(拼音 / 工号,登录用)"
                     rules={[
                       { required: true, min: 2, max: 64 },
                       { pattern: /^[a-zA-Z0-9._-]+$/, message: '仅字母/数字/._- 组成' },
                     ]}
                     extra="提交后不可改;本地用户无飞书身份,登录名是唯一标识。登录名为大陆手机号时,将自动绑定为该账号的登录手机号。">
            <Input placeholder="zhangsan / 10086" autoFocus />
          </Form.Item>
          <Form.Item name="name" label="姓名" rules={[{ required: true, max: 128 }]}>
            <Input placeholder="张三" />
          </Form.Item>
          <Form.Item name="email" label="邮箱(可选)">
            <Input placeholder="zhangsan@example.com" />
          </Form.Item>
          {/* F7: 组选项按身份切换(条件挂载,两分支 Form.Item 同名 group_ids,提交逻辑不变):
              被授权非管理员 = me.user_create_groups(授权目标组,静态集合);
              管理员 = AdminGroupIdsSelect(useDirectoryGroups 全量,既有行为不变) */}
          {isDelegated ? (
            <Form.Item name="group_ids" label="用户组(可选)"
                       extra="仅可选择管理员授权的用户组;可不选">
              <Select
                mode="multiple"
                showSearch
                optionFilterProp="label"
                allowClear
                placeholder="选择用户组(可多选)"
                options={(me.user_create_groups ?? []).map(g => ({ value: g.id, label: g.name }))}
                notFoundContent="无可用用户组"
              />
            </Form.Item>
          ) : (
            <AdminGroupIdsSelect />
          )}
          <Alert type="info" showIcon style={{ marginBottom: 8 }}
                 message="创建成功后会显示一次性临时密码,用户首次登录需改密。" />
        </Form>
      </Modal>
      <TempPasswordModal open={!!created} password={created?.temporary_password ?? null}
                         onClose={() => setCreated(null)}
                         title="用户已创建" />
    </>
  );
}

/** 管理员路径的建号组多选(F3.1 全量组选项)。独立子组件隔离 useDirectoryGroups:
 *  被授权非管理员态不挂载、不发 /admin/directory/groups 请求(隔离在 GroupSearchSelect
 *  内部,同样不挂载)。§12:选项来源升级为服务端检索(GroupSearchSelect 内部自挂
 *  useDirectoryGroups(词, 200)),Form.Item name/extra 与提交体不变。 */
function AdminGroupIdsSelect() {
  return (
    <Form.Item name="group_ids" label="用户组(可选)"
               extra="创建后直接加入所选组并即时生效;可不选,之后在用户组里再加">
      <GroupSearchSelect />
    </Form.Item>
  );
}

// ─── 编辑用户(F4.1:姓名 / 邮箱 / 所属用户组)──────────────────────────────
/** 条件挂载(行内仅在打开时 render):detail/groups 请求只在弹窗打开时发出。*/
function EditUserModal({ user, onClose }: { user: DirectoryUser; onClose: () => void }) {
  const [form] = Form.useForm();
  const { message } = App.useApp();
  // 回显:GET /admin/directory/users/{id}(含 group_ids,§2)
  const { data: detail } = useDirectoryUserDetail(user.id);
  const update = useUpdateUser();
  // §13(2026-11-16 ③):编辑弹窗对非 admin 可达后,组选项按身份切换 — 被授权非管理员
  // 不挂 GroupSearchSelect(其内部 useDirectoryGroups 打 admin-only 的
  // /admin/directory/groups,非 admin 403),改用 me.user_create_groups 静态集合
  // (照 CreateUserModal isDelegated 分支;两分支 Form.Item 同名 group_ids,提交体不变)。
  const { data: me } = useMe();
  const isDelegated = !!me && me.is_system_admin === false;

  // 回显走 initialValues 数据驱动,不用 setFieldsValue:本组件按次开关条件挂载
  // (每次打开都是新 Form 实例),缓存命中时 detail 首帧即到,useEffect 里的
  // setFieldsValue 会先于 Form 字段注册执行 → 二次打开 name/email/组全空(P1 根治)。
  // detail 未到时不渲染 Form(只渲染 Skeleton),字段注册时初值必然已就位。
  // username 只读不入表单
  // 管理员改创建人(2026-12-07 方案 §4.2.3,F7):preset 注入当前创建人防裸 UUID 回显
  // (UserPicker 只预拉前 20 条活跃用户,当前创建人不在其中 / 已停用时 Select 会显示
  // 一串 UUID;name 兜底「未知用户」)。detail 就位后才渲染 Form,preset 时序无虞。
  const creatorPreset = detail?.created_by
    ? [{
        id: detail.created_by,
        name: detail.created_by_name ?? '未知用户',
        username: null, email: null, open_id: null, union_id: null,
      }]
    : undefined;
  const submit = async () => {
    // 「详情未回显前保存禁用」双保险:按钮 disabled 之外这里再挡一层 ——
    // 无 detail 提交会以空 group_ids 全量同步,把用户移出全部组
    if (!detail) return;
    try {
      const v = await form.validateFields();
      const body: DirectoryUserUpdateIn = {
        name: v.name.trim(),
        // D6: 留空 = 显式提交 null 清空
        email: v.email?.trim() || null,
        // D3: 全量同步终态(清空选择 = 移出全部组;后端 diff 加/移双写)
        group_ids: (v.group_ids ?? []) as string[],
      };
      // F7: 仅系统管理员且「实际改了创建人」时携带(未改不传 —— 原创建人为 null /
      // 已停用时,重提交原值会被后端 422 校验误拦,D5;非管理员携带后端一律 403)
      if (!isDelegated && v.created_by && v.created_by !== detail.created_by) {
        body.created_by = v.created_by;
      }
      await update.mutateAsync({ userId: user.id, body });
      message.success(`已保存 ${user.name} 的资料`);
      onClose();
    } catch (e) {
      if ((e as { errorFields?: unknown }).errorFields) return;
      message.error(errorMessage(e, '保存失败'));
    }
  };

  return (
    <Modal title={`编辑用户 — ${user.name}`} open onCancel={onClose}
           destroyOnHidden confirmLoading={update.isPending}
           onOk={submit} okText="保存"
           okButtonProps={{ disabled: !detail }}>
      {!detail ? (
        <Skeleton active paragraph={{ rows: 2 }} style={{ marginBottom: 12 }} />
      ) : (
        <Form form={form} layout="vertical"
              initialValues={{
                name: detail.name,
                email: detail.email ?? '',
                group_ids: detail.group_ids ?? [],
                // F7: 创建人回显(仅系统管理员可见字段;无来源 null → undefined 留空)
                created_by: detail.created_by ?? undefined,
              }}>
          <Form.Item label="登录名" extra="创建后不可改">
            <Input value={user.username || '—'} disabled />
          </Form.Item>
          {/* 建号自动绑定(2026-11-25 F6):绑定手机号只读回显(与「登录名」同款 disabled
              Input;完整号明文不脱敏 — D1 用户拍板;未绑定显示「—」。Form 只在 detail
              就位后渲染,展示天然在数据就位后出现) */}
          <Form.Item label="绑定手机号" extra="登录名为大陆手机号时建号即自动绑定;此处不可修改">
            <Input value={detail.phone ?? '—'} disabled />
          </Form.Item>
          <Form.Item name="name" label="姓名" rules={[{ required: true, max: 128 }]}>
            <Input placeholder="张三" autoFocus />
          </Form.Item>
          <Form.Item name="email" label="邮箱"
                     extra="留空提交 = 清空邮箱">
            <Input placeholder="zhangsan@example.com" />
          </Form.Item>
          {/* 管理员改创建人(2026-12-07 方案 §4.2.3,F7):仅 !isDelegated(系统管理员)
              渲染,非管理员不出现该字段(后端对非 admin 携 created_by 的 PATCH 强拦截
              403)。复用 UserPicker 单选;creatorPreset 注入当前创建人防裸 UUID 回显 */}
          {!isDelegated && (
            <Form.Item name="created_by" label="创建人"
                       extra="账号归属的负责人;变更后仅新创建人可查看并管理该账号">
              <UserPicker multiple={false} placeholder="选择创建人" preset={creatorPreset} />
            </Form.Item>
          )}
          {/* §13: 组选项按身份切换(条件挂载,两分支 Form.Item 同名 group_ids,提交体不变):
              被授权非管理员 = me.user_create_groups(授权目标组,静态集合);
              管理员 = GroupSearchSelect(§12 服务端检索,既有行为不变)。
              回显 initialValues=detail.group_ids 不变 — 越界组 id 无对应选项时
              antd Select 显示 id 原文(已知边界,§13 已记) */}
          {isDelegated ? (
            <Form.Item name="group_ids" label="所属用户组"
                       extra="仅可选择管理员授权的用户组;保存按此处勾选全量同步,移出组将立即失去该组授予的全部权限">
              <Select
                mode="multiple"
                showSearch
                optionFilterProp="label"
                allowClear
                placeholder="选择用户组(可多选)"
                options={(me.user_create_groups ?? []).map(g => ({ value: g.id, label: g.name }))}
                notFoundContent="无可用用户组"
              />
            </Form.Item>
          ) : (
            <Form.Item name="group_ids" label="所属用户组"
                       extra="保存按此处勾选全量同步;移出组将立即失去该组授予的全部权限">
              {/* §12: 选项来源升级为 GroupSearchSelect(服务端检索防抖),Form.Item
                  name/extra 与全量同步提交体不变 */}
              <GroupSearchSelect />
            </Form.Item>
          )}
        </Form>
      )}
    </Modal>
  );
}

// ─── 临时密码展示(创建 / 重置共用,只回显一次)────────────────────────────
function TempPasswordModal({ open, password, onClose, title }: {
  open: boolean; password: string | null; onClose: () => void; title?: string;
}) {
  const { message } = App.useApp();
  // F1: 统一复制入口 — HTTP 非安全上下文自动降级 execCommand
  const copy = () => {
    if (!password) return;
    if (copyToClipboard(password)) message.success('已复制');
    else message.error('复制失败,请手动选中');
  };
  return (
    <Modal title={title || '临时密码'} open={open} onCancel={onClose}
           footer={<Button type="primary" onClick={onClose}>完成</Button>}>
      <p style={{ fontSize: 13, color: 'var(--ms-ink-muted)', lineHeight: 1.7, marginTop: 0 }}>
        这是<strong>唯一一次</strong>展示,不会写入日志 / 审计。请直接交给对方,首次登录后必须修改。
      </p>
      <div style={{
        display: 'flex', alignItems: 'center', gap: 8,
        padding: '12px 14px', background: 'var(--ms-canvas)',
        border: '1px solid var(--ms-hairline)', borderRadius: 'var(--ms-radius-sm)',
      }}>
        <KeyRound size={15} strokeWidth={1.8} style={{ color: 'var(--ms-ink-muted)', flexShrink: 0 }} />
        <code style={{
          flex: 1, fontFamily: 'var(--ms-font-mono)', fontSize: 15,
          color: 'var(--ms-ink)', letterSpacing: '0.04em',
          overflowWrap: 'anywhere',
        }}>{password}</code>
        <Button size="small" onClick={copy}>复制</Button>
      </div>
    </Modal>
  );
}
