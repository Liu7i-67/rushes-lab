/**
 * /subscriptions — 我的订阅(2026-12-03 项目订阅 F1/F2/F4/F5/F17)。
 *
 * 列表:项目名 + code、通知方式 Tag、企微 webhook 打码、创建时间;行内编辑 /
 * Popconfirm 删除。所有登录用户可见(AppShell 已过登录闸,页面不设 admin 门)。
 * 新建/编辑统一走 SubscriptionFormModal(项目多选 + 渠道 + 联动 webhook)。
 */
import { useState } from 'react';
import { App, Button, Empty, Popconfirm, Skeleton, Tag, Typography } from 'antd';
import { BellRing, Pencil, Plus, Trash2 } from 'lucide-react';
import dayjs from 'dayjs';
import 'dayjs/locale/zh-cn';
import relativeTime from 'dayjs/plugin/relativeTime';
import { useDeleteSubscription, useSubscriptions } from '../api/hooks';
import type { Subscription } from '../api/types';
import { SubscriptionFormModal } from '../components/SubscriptionFormModal';

dayjs.extend(relativeTime);
dayjs.locale('zh-cn');

/** 通知方式 → Tag 文案/颜色(后端 channels ⊆ {app, wecom}缺 key 回落 token)。 */
const CHANNEL_LABEL: Record<string, string> = {
  app: 'App 提醒',
  wecom: '企业微信机器人',
};
const CHANNEL_COLOR: Record<string, string> = {
  app: 'blue',
  wecom: 'green',
};

/** webhook 打码:只露 key 尾 4 位(如 https://qyapi…****abcd),完整地址不进 DOM。 */
const maskWebhook = (url: string): string => {
  const key = url.split('key=')[1] ?? '';
  const tail = key.length >= 4 ? key.slice(-4) : url.slice(-4);
  return `https://qyapi…****${tail}`;
};

function SubscriptionRow({ s, onEdit }: {
  s: Subscription;
  onEdit: (s: Subscription) => void;
}) {
  const del = useDeleteSubscription();
  const { message } = App.useApp();

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'flex-start',
        gap: 12,
        padding: '14px 16px',
        background: 'transparent',
        borderRadius: 'var(--ms-radius-md)',
        transition: 'background var(--ms-dur-fast) var(--ms-ease)',
      }}
      onMouseEnter={e => { e.currentTarget.style.background = 'var(--ms-hairline-soft)'; }}
      onMouseLeave={e => { e.currentTarget.style.background = 'transparent'; }}
    >
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
          <Typography.Text strong style={{ fontSize: 13.5, color: 'var(--ms-ink)' }}>
            {s.project_name}
          </Typography.Text>
          <Typography.Text
            style={{
              fontSize: 11.5, color: 'var(--ms-ink-subtle)',
              fontFamily: 'var(--ms-font-mono)',
            }}
          >
            {s.project_code}
          </Typography.Text>
        </div>
        <div style={{ marginTop: 6, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          {s.channels.map(c => (
            <Tag key={c} color={CHANNEL_COLOR[c] || 'default'} style={{ margin: 0 }}>
              {CHANNEL_LABEL[c] || c}
            </Tag>
          ))}
          {s.wecom_webhook && (
            <Typography.Text
              style={{
                fontSize: 11.5, color: 'var(--ms-ink-subtle)',
                fontFamily: 'var(--ms-font-mono)',
              }}
            >
              {maskWebhook(s.wecom_webhook)}
            </Typography.Text>
          )}
        </div>
        <div style={{ marginTop: 4, fontSize: 11.5, color: 'var(--ms-ink-subtle)' }}>
          {dayjs(s.created_at).fromNow()} 订阅
        </div>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0, paddingTop: 2 }}>
        <Button
          size="small"
          type="text"
          icon={<Pencil size={13} strokeWidth={1.8} />}
          onClick={() => onEdit(s)}
        >
          编辑
        </Button>
        <Popconfirm
          title="删除订阅"
          description={`不再关注「${s.project_name}」的上传提醒?`}
          okText="删除"
          cancelText="取消"
          okButtonProps={{ danger: true, loading: del.isPending }}
          onConfirm={() => {
            del.mutate(s.id, { onSuccess: () => message.success('已删除订阅') });
          }}
        >
          <Button
            size="small"
            type="text"
            danger
            icon={<Trash2 size={13} strokeWidth={1.8} />}
          >
            删除
          </Button>
        </Popconfirm>
      </div>
    </div>
  );
}

export default function SubscriptionsPage() {
  const { data, isLoading } = useSubscriptions();
  const [modalOpen, setModalOpen] = useState(false);
  // 编辑目标与开关分开存:关闭动画期间目标保持,destroyOnHidden 重建表单后清干净
  const [editTarget, setEditTarget] = useState<Subscription | undefined>(undefined);

  const items = data ?? [];

  const openCreate = () => {
    setEditTarget(undefined);
    setModalOpen(true);
  };
  const openEdit = (s: Subscription) => {
    setEditTarget(s);
    setModalOpen(true);
  };

  return (
    <div style={{ maxWidth: 860, margin: '0 auto' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 20 }}>
        <BellRing size={18} strokeWidth={1.8} color="var(--ms-ink-muted)" />
        <h1 style={{
          fontFamily: 'var(--ms-font-display)', fontWeight: 500,
          fontSize: 22, margin: 0, color: 'var(--ms-ink)',
        }}>
          我的订阅
        </h1>
        <span style={{ fontSize: 12.5, color: 'var(--ms-ink-subtle)' }}>
          {items.length > 0 ? `${items.length} 个项目` : ''}
        </span>
        <div style={{ flex: 1 }} />
        <Button
          type="primary"
          icon={<Plus size={14} />}
          onClick={openCreate}
        >
          新建订阅
        </Button>
      </div>

      <div style={{
        fontSize: 12.5, color: 'var(--ms-ink-subtle)', marginBottom: 14, lineHeight: 1.7,
      }}>
        关注项目后,有新素材上传会通过所选方式提醒(App 站内通知 / 企业微信机器人);
        同一项目 1 分钟内的多次上传合并为一次提醒。
      </div>

      {isLoading ? (
        <Skeleton active paragraph={{ rows: 6 }} />
      ) : items.length === 0 ? (
        <Empty
          description="还没有订阅 — 点「新建订阅」关注感兴趣的项目"
          style={{ marginTop: 80, color: 'var(--ms-ink-subtle)' }}
        />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {items.map(s => (
            <SubscriptionRow key={s.id} s={s} onEdit={openEdit} />
          ))}
        </div>
      )}

      <SubscriptionFormModal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        subscription={editTarget}
      />
    </div>
  );
}
