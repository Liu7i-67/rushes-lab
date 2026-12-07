/**
 * ClaimMemberModal — 用户模块「认领成员」弹窗(2026-12-07 方案 §4.2.2,F1-F6)。
 * 被授权组长 / 系统管理员按登录名 / 姓名模糊搜索可认领账号(点击「查询」或回车触发,
 * 严禁每敲一字发请求),三态行渲染:claimable 可认领 / ineligible 规则 1 拦截置灰
 * (组越权 / 管理员 / 本人 / 无组·无源,D1/D2)/ already_claimed 已被认领置灰。
 * 二次确认后 POST /users/{id}/claim 把创建人变更为当前用户;409(他人抢先认领)提示
 * 后自动重查,方便组长连续认领多名组员。
 * 独立组件:AdminUsersPage 已 585 行,弹窗逻辑全部内聚在此,主页面只放入口按钮。
 */
import { Alert, App, Button, Empty, Input, Modal, Spin } from 'antd';
import { Search, UserCheck } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '../api/client';
import { useClaimableUsers, useClaimMember } from '../api/hooks';
import type { ClaimableUserItem } from '../api/types';

/** 搜索返回上限(后端默认 20、上限 50;前端固定 20,超出走「精确关键词」轻提示)。 */
const CLAIM_SEARCH_LIMIT = 20;

export function ClaimMemberModal({ onClose }: { onClose: () => void }) {
  const { message, modal } = App.useApp();
  const [q, setQ] = useState('');
  // 点击「查询」/回车才置值(null = 未查询初始态)→ useClaimableUsers 由它驱动取数
  const [submittedQ, setSubmittedQ] = useState<string | null>(null);
  const search = useClaimableUsers(
    submittedQ === null ? null : { q: submittedQ, limit: CLAIM_SEARCH_LIMIT },
  );
  const claim = useClaimMember();

  // 认领成功 / 409 并发抢占后重查当前关键词,弹窗内该行同步刷新(F5/F6)
  const requery = () => { if (submittedQ !== null) void search.refetch(); };

  const runSearch = () => {
    const kw = q.trim();
    if (!kw) return; // 空白禁用(按钮 disabled + 回车双保险,F2)
    setSubmittedQ(kw);
  };

  const confirmClaim = (item: ClaimableUserItem) => {
    modal.confirm({
      title: `确认认领成员「${item.name}」？`,
      content: `登录名：${item.username ?? '—'}。认领成功后，该成员的创建人将变更为你，你将可以在用户列表中查看并管理（编辑/停用/重置密码）该账号。`,
      okText: '确认认领',
      cancelText: '取消',
      onOk: async () => {
        try {
          await claim.mutateAsync(item.id);
          message.success(`已成功认领 ${item.name}`);
          requery();
        } catch (e) {
          // 409 = 他人抢先认领(后端 detail 带最新创建人姓名,F6);提示后自动重查刷新该行
          message.warning(errorMessage(e, '认领失败'));
          requery();
        }
      },
    });
  };

  const items = search.data?.items ?? [];
  const total = search.data?.total ?? 0;

  return (
    <Modal title="认领成员" open onCancel={onClose} footer={null} width={600}>
      {/* 搜索区:输入登录名或姓名 + 【查询】(空白禁用);回车等效点击 */}
      <div style={{ display: 'flex', gap: 8, marginBottom: 12 }}>
        <Input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onPressEnter={runSearch}
          allowClear
          placeholder="输入登录名或姓名进行模糊搜索"
          style={{ flex: 1 }}
          autoFocus
        />
        <Button type="primary" icon={<Search size={14} strokeWidth={2} />}
                disabled={!q.trim()} loading={search.isFetching} onClick={runSearch}>
          查询
        </Button>
      </div>

      {/* 未查询初始态:引导文案(F2) */}
      {submittedQ === null ? (
        <div style={{
          padding: '48px 0', textAlign: 'center',
          fontSize: 13, color: 'var(--ms-ink-muted)',
        }}>
          <UserCheck size={28} strokeWidth={1.5}
                     style={{ color: 'var(--ms-ink-subtle)', marginBottom: 12 }} />
          <div>输入成员登录名或姓名，点击查询查找可认领账号</div>
        </div>
      ) : search.isFetching && !search.data ? (
        <div style={{ padding: '48px 0', textAlign: 'center' }}><Spin /></div>
      ) : search.isError ? (
        // 查询失败(网络错/5xx):明示错误 + 重试当前 submittedQ 查询,不能误报「未找到」
        <Alert
          type="error"
          showIcon
          message="成员搜索失败"
          description={errorMessage(search.error, '请稍后重试')}
          action={<Button size="small" onClick={() => void search.refetch()}>重试</Button>}
        />
      ) : items.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
               description={<span style={{ color: 'var(--ms-ink-subtle)' }}>未找到匹配成员</span>}
               style={{ padding: '32px 0' }} />
      ) : (
        <>
          {/* total > 返回条数:顶部轻提示「结果过多请精确关键词」(F2) */}
          {total > items.length && (
            <div style={{
              marginBottom: 8, padding: '6px 12px', fontSize: 12,
              color: 'var(--ms-amber)', background: 'var(--ms-amber)14',
              borderRadius: 'var(--ms-radius-sm)',
            }}>
              共匹配 {total} 人，当前展示前 {items.length} 条，请输入更精确的关键词缩小范围
            </div>
          )}
          <div style={{
            display: 'flex', flexDirection: 'column', gap: 8,
            maxHeight: 400, overflowY: 'auto',
          }}>
            {items.map(item => (
              <ClaimRow key={item.id} item={item}
                        claiming={claim.isPending && claim.variables === item.id}
                        onClaim={() => confirmClaim(item)} />
            ))}
          </div>
        </>
      )}
    </Modal>
  );
}

// ─── 结果行(F3/F4 三态渲染)─────────────────────────────────────────────────
function ClaimRow({ item, claiming, onClaim }: {
  item: ClaimableUserItem; claiming: boolean; onClaim: () => void;
}) {
  const claimable = item.claim_status === 'claimable';
  return (
    <div
      onClick={claimable ? onClaim : undefined}
      style={{
        display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap',
        padding: '10px 14px', background: 'var(--ms-surface)',
        border: '1px solid var(--ms-hairline)', borderRadius: 'var(--ms-radius-md)',
        opacity: claimable ? 1 : 0.55,
        cursor: claimable ? 'pointer' : 'not-allowed',
      }}
    >
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 13, fontWeight: 500, color: 'var(--ms-ink)' }}>
            {item.name}
          </span>
          <span style={{
            fontFamily: 'var(--ms-font-mono)', fontSize: 11.5,
            color: 'var(--ms-ink-muted)',
          }}>
            {item.username || '—'}
          </span>
          {/* 启用/停用小标签(D3:停用账号可正常认领,徽标仅提示状态) */}
          <span style={{
            fontFamily: 'var(--ms-font-mono)', fontSize: 10.5, fontWeight: 500,
            padding: '1px 7px', borderRadius: 3,
            color: item.is_active ? 'var(--ms-emerald)' : 'var(--ms-crimson)',
            background: item.is_active ? 'var(--ms-emerald)14' : 'var(--ms-crimson)14',
          }}>
            {item.is_active ? '启用' : '停用'}
          </span>
        </div>
        {/* 所属用户组标签列表(便于组长识别是否本人组内成员;无组不渲染) */}
        {item.group_names.length > 0 && (
          <div style={{ marginTop: 4, display: 'flex', gap: 4, flexWrap: 'wrap' }}>
            {item.group_names.map(g => (
              <span key={g} style={{
                fontSize: 11, padding: '1px 6px', borderRadius: 3,
                color: 'var(--ms-ink-muted)', border: '1px solid var(--ms-hairline)',
              }}>
                {g}
              </span>
            ))}
          </div>
        )}
      </div>
      {claimable ? (
        <Button size="small" type="primary" loading={claiming}
                onClick={(e) => { e.stopPropagation(); onClaim(); }}>
          认领
        </Button>
      ) : item.claim_status === 'ineligible' ? (
        <span style={{ fontSize: 12, color: 'var(--ms-ink-muted)', flexShrink: 0 }}>
          你无法认领该成员
        </span>
      ) : (
        // 已被认领:两行文案(span 内不可嵌 div,用块级 span 保持同款排版)
        <div style={{
          fontSize: 12, color: 'var(--ms-ink-muted)', flexShrink: 0, lineHeight: 1.5,
        }}>
          <span style={{ display: 'block' }}>该成员已被认领</span>
          <span style={{ display: 'block' }}>创建人：{item.created_by_name ?? '—'}</span>
        </div>
      )}
    </div>
  );
}
