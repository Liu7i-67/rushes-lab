/**
 * SubscriptionFormModal — 订阅新建/编辑弹窗(2026-12-03 项目订阅 F2/F3/F4)。
 *
 * 新建:项目多选(useAllProjects,1..50)+ 通知方式 CheckboxGroup(1..2)+
 * 勾选企微时 shouldUpdate 条件挂载必填 webhook 输入(官方域 + UUID key 正则,
 * 与后端 422 校验同款,前端先行拦截)。
 * 编辑:单订阅 —— channels 与 webhook 可改,项目只读(改项目=删了重订,后端不收)。
 * 409(重复/超限)/ 404(项目不可见)走全局 mutationCache toast,本地不重复弹。
 */
import { useMemo } from 'react';
import { App, Checkbox, Form, Input, Modal, Select } from 'antd';
import { useAllProjects, useCreateSubscriptions, useUpdateSubscription } from '../api/hooks';
import type { Subscription, SubscriptionChannel } from '../api/types';

/** 企微群机器人 webhook 官方格式(§5;与后端 POST/PATCH 校验正则逐字一致)。 */
const WECOM_WEBHOOK_PATTERN =
  /^https:\/\/qyapi\.weixin\.qq\.com\/cgi-bin\/webhook\/send\?key=[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;

/** 单次新建项目数上限(§5 入参约束;后端复检)。 */
const MAX_PROJECTS_PER_CREATE = 50;

const CHANNEL_OPTIONS: { value: SubscriptionChannel; label: string }[] = [
  { value: 'app', label: 'App 提醒(站内通知中心 + 桌面通知)' },
  { value: 'wecom', label: '企业微信机器人(推送到群)' },
];

export function SubscriptionFormModal({ open, onClose, subscription }: {
  open: boolean;
  onClose: () => void;
  /** 有值 = 编辑模式(channels/webhook 可改,项目只读);无值 = 新建。 */
  subscription?: Subscription;
}) {
  const [form] = Form.useForm();
  const { message } = App.useApp();
  const create = useCreateSubscriptions();
  const update = useUpdateSubscription();
  const isEdit = !!subscription;

  // 项目候选 = 全量可见项目(useAllProjects 循环翻页;编辑模式项目只读,不取数)
  const { data: projects, isLoading: projectsLoading } = useAllProjects(open && !isEdit);
  const projectById = useMemo(
    () => new Map((projects ?? []).map(p => [p.id, p])),
    [projects],
  );
  const projectOptions = useMemo(
    // label 用 name 字符串:showSearch 的 optionFilterProp="label" 需要纯文本过滤
    () => (projects ?? []).map(p => ({ value: p.id, label: p.name })),
    [projects],
  );

  const submit = async () => {
    try {
      const v = await form.validateFields();
      const channels = (v.channels ?? []) as SubscriptionChannel[];
      const webhook = typeof v.wecom_webhook === 'string' ? v.wecom_webhook.trim() : undefined;
      // 仅 channels 含 wecom 时携带 webhook(不带 = 后端保留库内值;带 wecom 不带 webhook
      // 会被后端 422,前端 required 规则先行拦截)
      const webhookField = channels.includes('wecom') && webhook
        ? { wecom_webhook: webhook }
        : {};
      if (isEdit && subscription) {
        await update.mutateAsync({ subscriptionId: subscription.id, channels, ...webhookField });
        message.success('订阅已更新');
      } else {
        const projectIds = (v.project_ids ?? []) as string[];
        await create.mutateAsync({ project_ids: projectIds, channels, ...webhookField });
        message.success(`已订阅 ${projectIds.length} 个项目`);
      }
      onClose();
    } catch (e) {
      if ((e as { errorFields?: unknown }).errorFields) return; // 表单校验:字段已标红,静默
      // 服务端错误(409 重复/超限、404 项目不可见等):全局 mutationCache 已 toast
      // —— 本地不再重复弹,弹窗保持打开让用户改完重试
    }
  };

  return (
    <Modal
      title={isEdit ? '编辑订阅' : '新建订阅'}
      open={open}
      onCancel={onClose}
      destroyOnHidden
      width="min(560px, calc(100vw - 16px))"
      confirmLoading={isEdit ? update.isPending : create.isPending}
      onOk={submit}
      okText={isEdit ? '保存' : '创建'}
    >
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        initialValues={subscription
          ? {
              channels: subscription.channels,
              wecom_webhook: subscription.wecom_webhook ?? undefined,
            }
          : { channels: ['app' as SubscriptionChannel] }}
      >
        {isEdit ? (
          // F4:项目不可改(改项目=删了重订),只读回显 name + code
          <Form.Item label="项目" extra="订阅的项目不可更改;如需更换请删除后重新订阅">
            <Input
              value={`${subscription.project_name}(${subscription.project_code})`}
              disabled
            />
          </Form.Item>
        ) : (
          <Form.Item
            name="project_ids"
            label={`项目(可多选,一次最多 ${MAX_PROJECTS_PER_CREATE} 个)`}
            rules={[
              { required: true, message: '请至少选择一个项目' },
              {
                validator: (_, val: string[] | undefined) =>
                  val && val.length > MAX_PROJECTS_PER_CREATE
                    ? Promise.reject(new Error(`单次最多订阅 ${MAX_PROJECTS_PER_CREATE} 个项目`))
                    : Promise.resolve(),
              },
            ]}
          >
            <Select
              mode="multiple"
              showSearch
              optionFilterProp="label"
              allowClear
              loading={projectsLoading}
              placeholder="选择要关注的项目(新素材上传时提醒)"
              notFoundContent="无可订阅项目"
              options={projectOptions}
              // name 主行 + code 副行(AdminUsersPage 多选惯例的渲染扩展;
              // 过滤仍走 label 纯文本)
              optionRender={(option) => {
                const p = projectById.get(String(option.value));
                return (
                  <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
                    <span>{p?.name ?? String(option.label)}</span>
                    <span style={{
                      fontSize: 11,
                      color: 'var(--ms-ink-subtle)',
                      fontFamily: 'var(--ms-font-mono)',
                    }}>
                      {p?.code}
                    </span>
                  </div>
                );
              }}
            />
          </Form.Item>
        )}

        <Form.Item
          name="channels"
          label="通知方式"
          rules={[{ required: true, type: 'array', min: 1, message: '请至少选择一种通知方式' }]}
        >
          <Checkbox.Group options={CHANNEL_OPTIONS} />
        </Form.Item>

        {/* 勾选企微才挂载 webhook 输入(RequestAccessModal shouldUpdate 先例);
            取消勾选即卸载(preserve=false),提交时不携带 */}
        <Form.Item shouldUpdate={(p, c) => p.channels !== c.channels} noStyle>
          {({ getFieldValue }) => ((getFieldValue('channels') ?? []) as string[]).includes('wecom') && (
            <Form.Item
              name="wecom_webhook"
              label="企业微信机器人 Webhook"
              rules={[
                { required: true, message: '勾选企业微信机器人时必须填写 webhook 地址' },
                { pattern: WECOM_WEBHOOK_PATTERN, message: '格式不正确:需为 qyapi.weixin.qq.com 官方群机器人地址' },
              ]}
              extra="群聊 → 设置 → 群机器人 → 添加 → 复制 Webhook 地址"
            >
              <Input
                placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=01234567-89ab-cdef-0123-456789abcdef"
                autoComplete="off"
              />
            </Form.Item>
          )}
        </Form.Item>
      </Form>
    </Modal>
  );
}
