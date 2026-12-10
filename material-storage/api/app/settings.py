"""Pydantic Settings — env-driven config(12-factor)。"""
from typing import Any

from pydantic import Field, PostgresDsn, RedisDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ─── app ──────────────────────────────────────────────────────────────────
    env: str = "dev"
    log_level: str = "INFO"
    log_format: str = "json"          # "json" | "console"

    # ─── postgres ─────────────────────────────────────────────────────────────
    db_url: PostgresDsn = Field(..., description="postgresql+asyncpg://...")

    # ─── redis(cache + arq broker)────────────────────────────────────────────
    redis_url: RedisDsn = Field(..., description="redis://...")

    # ─── MinIO / S3 ───────────────────────────────────────────────────────────
    minio_endpoint_internal: str = Field(..., description="容器内访问 MinIO 用,e.g. http://poc-pigsty-minio:9000")
    minio_endpoint_public: str = Field(..., description="浏览器访问 MinIO 用(签 presigned URL host),e.g. https://rusheslab.taoxiplan.com")
    minio_access_key: str
    minio_secret_key: str
    minio_default_bucket: str = "incoming"

    # ─── 缩略图分层(ADR-0008 P1:SSD 第二个 MinIO 专放缩略图)───────────────
    # 生产 LAN:内部端点指 poc-minio-thumbs(SSD 卷),公开端点与主 MinIO 同 host
    # (nginx 按 bucket 名 /ms-thumbs/ 路由到缩略图实例);留空 = 回落主 MinIO
    # (降级开关:配合 MINIO_THUMBNAIL_BUCKET 指回原片 bucket 即回滚,无需数据迁移)
    minio_thumbnail_endpoint_internal: str | None = Field(
        None, description="缩略图 MinIO 容器内 endpoint;None = 回落 minio_endpoint_internal(降级)"
    )
    minio_thumbnail_endpoint_public: str | None = Field(
        None, description="浏览器访问缩略图的 endpoint;None = 回落 minio_endpoint_public;"
                          "签名 host 必须与浏览器实际访问一致(P-10 类坑,见 poc/minio docker-compose 注释)"
    )
    minio_thumbnail_bucket: str = Field(
        "ms-thumbs", description="缩略图 bucket(SSD);降级 = 指回原片 bucket(如 ms-dev)"
    )

    # ─── OpenFGA ──────────────────────────────────────────────────────────────
    openfga_api_url: str = Field(..., description="e.g. http://poc-openfga:8080")
    openfga_store_id: str = Field(..., description="启动时通过 list stores + name=material-storage-poc 找;或固化")
    openfga_model_id: str | None = Field(None, description="可选;None = 用 store latest model")

    # ─── OIDC provider 留口(ADR-0007:#154 起飞书 OIDC 抽象为通用配置)─────
    # 默认空 dict = 纯本地登录。配置一个 provider 时走标准 authorization_code
    # + userinfo 流程(services/auth.py OIDCService)。
    # 形状:{"authorize_endpoint", "token_endpoint", "userinfo_endpoint",
    #        "client_id", "client_secret", "redirect_uri",
    #        "scope"(可选), "claims"(可选,{"sub","name","email"} claim 名映射)}
    # env 注入:OIDC_PROVIDER='{"authorize_endpoint": "...", ...}'(JSON 字符串)
    oidc_provider: dict[str, Any] = Field(
        default_factory=dict,
        description="可选 OIDC provider 配置;默认空 = 纯本地账号密码登录",
    )

    # web 前端 base URL — 分享短链 / 前端回跳等用
    web_app_base_url: str = Field(
        ...,
        description="e.g. https://rusheslab.taoxiplan.com/ms-static/web/ — 末尾带斜杠",
    )

    # CORS — 默认从 web_app_base_url derive(同源场景够用);需要额外 origin 时
    # 设 env CORS_ALLOW_ORIGINS=https://a.com,https://b.com(逗号分隔)
    cors_allow_origins: str | None = Field(
        None,
        description="逗号分隔的 origin allow list;留空 = 自动从 web_app_base_url derive",
    )

    # ─── session JWT ─────────────────────────────────────────────────────────
    session_jwt_secret: str = Field(..., description="HS256 签名密钥,至少 32 字节随机")
    session_jwt_alg: str = "HS256"
    # #149:本地认证主路径下会话期默认 7 天(局域网使用,降低频繁登录摩擦)
    session_jwt_ttl_seconds: int = 7 * 24 * 3600
    session_cookie_name: str = "ms_session"
    session_cookie_secure: bool = True
    session_cookie_samesite: str = "lax"     # H5 webview 同站访问,lax 足够

    # ─── 本地账号密码登录(#149)─────────────────────────────────────────────
    # 登录限流:同一 username / 同一 IP 连续失败 auth_max_failures 次,
    # 锁定 auth_lock_seconds 秒(Redis 计数,per IP + per username 双维度)
    auth_max_failures: int = 5
    auth_lock_seconds: int = 15 * 60
    # 密码策略:最小长度;且必须同时含字母和数字(validate_password_policy 判定)
    auth_password_min_length: int = 8

    # ─── presigned URL TTL ────────────────────────────────────────────────────
    presigned_normal_ttl_seconds: int = 900       # 15 min,普通文件
    presigned_sensitive_ttl_seconds: int = 600    # 10 min,敏感文件(配合 OpenFGA grant duration)
    # 仅分片 PUT 签名(GET /uploads/{id}/parts/{n});21600s(6 h)支撑 iOS 后台
    # 全量入队(2026-12-01 方案 §5.4:后台吞吐受限,2GB 视频后台需 2h+,2h 会
    # 中途过期;初版 7200s 见 docs/qdev/2026-11-27-ios-bg-upload.md §3 F8);
    # 普通下载/缩略图仍用 presigned_normal_ttl_seconds,不随本次放宽
    presigned_part_ttl_seconds: int = 21600       # 6 h,分片上传 PUT 签名

    # ─── 整夹/混合打包 ZIP 上限(2026-12-10 PC 项目详情页方案 §5.1 第 3 条)────
    # 归档打包(worker 复用 batch_download 基建)单次允许的文件数 / 折算体积
    # 上限;.env 可调(改后 ms-api/ms-worker 需 --force-recreate 重读)
    archive_download_max_files: int = Field(
        1000, ge=1, le=10000,
        description="整夹/混合打包 ZIP 单次最大文件数上限",
    )
    archive_download_max_bytes: int = Field(
        10 * 1024**3, ge=1024**2,
        description="整夹/混合打包 ZIP 单次最大折算体积上限(默认 10GiB,livp 按 3x 折算)",
    )

    # ─── audit 留存 ───────────────────────────────────────────────────────────
    audit_retention_days: int = 365

    # ─── 默认组织 ─────────────────────────────────────────────────────────────
    # PoC 单 org 场景:新 OIDC 登录的 user 自动绑入该 org;
    # create_project 时未指定 organization_id 也用此值
    default_organization_id: str | None = Field(
        None, description="UUID;留空则 user.organization_id 必须显式设置")

    # ─── SMTP(可选邮件通知 — #153;host/from 留空 = 关闭,no-op 零报错)────────
    # 企业邮箱就绪后填上即可启用:通知投递时同步发一封邮件到收件人 email
    smtp_host: str | None = Field(
        None, description="SMTP 服务器地址;留空 = 邮件通知关闭(仅应用内通知)")
    smtp_port: int = Field(587, description="SMTP 端口;465 隐式 SSL 用 smtp_use_ssl=true")
    smtp_username: str | None = Field(None, description="SMTP 登录用户名(可选)")
    smtp_password: str | None = Field(None, description="SMTP 登录密码(可选;仅存 .env,不进 git)")
    smtp_from_email: str | None = Field(
        None, description="发件人地址;与 smtp_host 同时非空才启用邮件通知")
    smtp_use_tls: bool = Field(True, description="587 端口 starttls(默认)")
    smtp_use_ssl: bool = Field(False, description="465 端口隐式 SSL;与 smtp_use_tls 互斥")

    @property
    def smtp_enabled(self) -> bool:
        """host + from_email 齐备才算启用;其余字段缺省不影响发送(匿名中继场景)。"""
        return bool(self.smtp_host and self.smtp_from_email)

    # ─── 百度网盘备份导入(方案 rushes-spec/material-storage/baidu-netdisk-backup-plan.md)──
    # 功能总开关(方案 §5.2):默认 false,未启用时 /api/v1/baidu/* 统一 404,
    # 前端菜单显隐读 /auth/me 的 baidu_backup_enabled;回滚急停也走此开关
    baidu_backup_enabled: bool = False
    # 百度开放平台应用凭证(方案 §8:hh2 .env 注入,不入库不入仓)
    baidu_app_key: str | None = Field(None, description="百度开放平台 AppKey")
    baidu_app_secret: str | None = Field(None, description="百度开放平台 SecretKey")
    # 绑定 token 的 Fernet 加密密钥材料(方案 §5.1);留空 = 由 sha256(session_jwt_secret)
    # 派生(启动打 warning:跨用途复用 JWT 密钥应被运维感知,生产建议显式配置)
    baidu_token_enc_key: str | None = Field(None, description="Fernet 密钥材料;留空回退派生")
    # ── 时延常量(方案 §10 批次 3 收进 Settings;生产默认,集成测试注入秒级值)──
    baidu_relay_after_s: int = 3300       # 55min 接力检查点(约束:RELAY+300 ≤ 3600 arq timeout)
    baidu_round_timeout_s: int = 172800   # 48h 单轮活跃时间上限(轮起点判停)
    baidu_lease_s: int = 60               # runner 租约(心跳)时长;≥ 2x 检查点周期
    baidu_sweep_throttle_s: int = 600     # sweeper 接管节流(dispatched_at 超此时长才可派发)
    baidu_part_size_bytes: int = 16 * 1024 * 1024  # multipart 分片(下限 5MiB,见校验)
    # ── 下载传输层容错(方案 baidu-import-transport-retry-plan.md §3.4;生产默认,
    # 单测/集成注入秒级值,勿吃真退避档)──
    baidu_stream_retry_max: int = 3       # 单次文件级尝试内传输中断+Range 被忽略共享的重试上限
    baidu_stream_retry_backoff_s: str = "2,5,15"  # 重试退避档(逗号分隔正整数;档位不足以末档延续)
    baidu_max_row_attempts: int = 10      # 行级 attempts 熔断阈值(bytes_done==0 零进展才熔断,§3.3)
    # ── API 端点(默认生产端点;集成测试/调试可注入本地 mock 桩,如 kill -9/SIGTERM
    # 故障注入把 openapi/pan 指向本地服务器;下载 CDN 白名单 *.pcs.baidu.com/
    # *.baidupcs.com 不受此影响,仍按宿主后缀硬校验)
    baidu_openapi_base_url: str = "https://openapi.baidu.com"  # OAuth authorize/token
    baidu_pan_base_url: str = "https://pan.baidu.com"          # xpan file/multimedia/nas
    # ── 并发与排队参数(方案 baidu-backup-multi-task-concurrency-plan.md §3.2;
    # env 可调不发版。⚠ 调 .env 后 docker compose restart 不重读 env_file,须按
    # 消费方分别 up -d --force-recreate:前三个消费方是 ms-worker,软上限消费在
    # ms-api,见方案 §3.2;vip 会员并行路数运行时消费也在 ms-worker(准入与
    # sweeper 均在 worker 进程),但启动校验 = ms-api + ms-worker 双容器,误配
    # 排查勿只盯 worker,见会员并发方案 §3.1)──
    baidu_admission_limit: int = Field(
        4, description="全局准入并发槽总数(VIP 分道:会员恒有 ≥2 槽可用,方案 §3.1)",
    )
    baidu_nonvip_admission_limit: int = Field(
        2, description="非会员道并发上限(非会员 = vip_type 0/NULL,§3.1)",
    )
    worker_max_jobs: int = Field(
        8, description="arq WorkerSettings.max_jobs 全池并发(§3.3:4 百度槽 + "
                       "≥4 缩略图/cron 槽;并发升 4 不动它会挤饿缩略图)",
    )
    baidu_max_active_tasks_per_binding: int = Field(
        5, description="同绑定活动任务软上限(§2.5 防滥用;check-then-insert 无 DB 兜底)",
    )
    baidu_vip_parallel_per_binding: int = Field(
        3, description="同绑定会员(vip_type≥1)准入代表数上限,即同绑定并行路数;"
                       "非会员绑定恒为 1(原语义);设 1 = 完全恢复原行为(回滚杆)",
    )

    def baidu_stream_backoff_steps(self) -> list[int]:
        """解析 BAIDU_STREAM_RETRY_BACKOFF_S 逗号串为 0 基退避档位列表(秒)。

        调用方索引一律钳位末档:steps[min(n, len(steps)) - 1](首次重试取档 0,
        档位不足时以最后一档延续);逐项为正整数由 validate_baidu_settings 断言。
        """
        return [
            int(part.strip())
            for part in self.baidu_stream_retry_backoff_s.split(",")
            if part.strip()
        ]

    def validate_baidu_settings(self) -> None:
        """百度备份配置的启动断言(方案 §6)——配置关系错误宁可启动失败,不带病运行。

        - RELAY_AFTER_S + 300 ≤ 3600:接力必须能在 arq job timeout(3600s)内触发;
          违反则接力永不触发、任务每小时被硬断退化到 sweeper 接管,噪音无告警
        - PART_SIZE_BYTES ≥ 5MiB:S3/MinIO complete 强制除末片外每片 ≥5MiB(EntityTooSmall)
        - STREAM_RETRY_BACKOFF_S:非空逗号分隔正整数串(流内重试退避档,§3.4);
          STREAM_RETRY_MAX / MAX_ROW_ATTEMPTS ≥ 1(并入下方正数校验组)
        - 并发红线(§3.2):1 ≤ NONVIP ≤ ADMISSION-2 —— 上限守住「会员恒有 ≥2 槽」
          承诺(只校验 ≤ 总数则运维配 2/2 会把 VIP 保证静默清零),下限 ≥1 防 2/0
          把非会员道清零饿死(排队无超时,round 为 NULL 不受 48h 判停);隐含
          ADMISSION ≥ 3。软上限 ≥1(配 0/负值会静默砖死创建与复活、恒 409 无启动报错)
        - VIP 并行路数(会员并发方案 §3.1):1 ≤ VIP_PARALLEL ≤ ADMISSION-1 ——
          下限 0/负值会静默砖死会员准入;上限 = limit-1(默认 3=4-1),配满 limit
          会令 GREATEST(limit - vip_count, 0)=0 配置性饿死全部非会员道且无启动
          报错,与上方 nonvip ≤ limit-2 红线同精神(方向相反),断言拦截
        """
        assert self.baidu_relay_after_s + 300 <= 3600, (
            f"BAIDU_RELAY_AFTER_S={self.baidu_relay_after_s} 必须满足 +300 ≤ 3600"
            "(接力须在 arq job timeout 内触发,见方案 §6)"
        )
        assert self.baidu_part_size_bytes >= 5 * 1024 * 1024, (
            f"BAIDU_PART_SIZE_BYTES={self.baidu_part_size_bytes} 必须 ≥ 5MiB"
            "(S3/MinIO complete 除末片外每片 ≥5MiB,见方案 §6)"
        )
        assert min(
            self.baidu_round_timeout_s, self.baidu_lease_s, self.baidu_sweep_throttle_s,
            self.baidu_stream_retry_max, self.baidu_max_row_attempts,
        ) > 0, "百度备份时延常量(ROUND_TIMEOUT/LEASE/SWEEP_THROTTLE/STREAM_RETRY_MAX/MAX_ROW_ATTEMPTS)必须为正数"
        raw_backoff = self.baidu_stream_retry_backoff_s.strip()
        assert raw_backoff, (
            "BAIDU_STREAM_RETRY_BACKOFF_S 不能为空"
            "(流内重试退避档,逗号分隔正整数串,如 2,5,15;见方案 §3.4)"
        )
        items = [part.strip() for part in raw_backoff.split(",")]
        assert all(part.isdigit() and int(part) > 0 for part in items), (
            f"BAIDU_STREAM_RETRY_BACKOFF_S={raw_backoff!r} 必须为逗号分隔的"
            "正整数串(如 2,5,15;逐项 >0,见方案 §3.4)"
        )
        assert (
            1 <= self.baidu_nonvip_admission_limit
            <= self.baidu_admission_limit - 2
        ), (
            f"BAIDU_NONVIP_ADMISSION_LIMIT={self.baidu_nonvip_admission_limit} 必须满足 "
            f"1 ≤ nonvip ≤ BAIDU_ADMISSION_LIMIT-2(当前 ADMISSION="
            f"{self.baidu_admission_limit};上限守住「会员恒有 ≥2 槽」、下限防非会员道"
            "清零饿死,见并发方案 §3.2)"
        )
        assert (
            1 <= self.baidu_vip_parallel_per_binding
            <= self.baidu_admission_limit - 1
        ), (
            f"BAIDU_VIP_PARALLEL_PER_BINDING={self.baidu_vip_parallel_per_binding} "
            f"必须满足 1 ≤ vip_parallel ≤ BAIDU_ADMISSION_LIMIT-1(当前 ADMISSION="
            f"{self.baidu_admission_limit};下限防 0/负值静默砖死会员准入,上限防配满 "
            "limit 后 GREATEST(limit-vip_count,0)=0 配置性饿死非会员道,见会员并发方案 §3.1)"
        )
        assert self.baidu_max_active_tasks_per_binding >= 1, (
            f"BAIDU_MAX_ACTIVE_TASKS_PER_BINDING="
            f"{self.baidu_max_active_tasks_per_binding} 必须 ≥ 1"
            "(配 0/负值会静默砖死创建与复活、恒 409 且无启动报错,见并发方案 §3.2)"
        )

    # ─── 阿里云短信(手机绑定/短信找回密码,方案 §5.8)────────────────────────
    # 方案:rushes-spec/material-storage/phone-bind-and-sms-password-reset-plan.md
    # 凭证不进仓库(D11):只进服务器 .env(dev/prod)+ 本地 scripts/env/aliyun-sms.env
    # (gitignored);AK/SK/验证码明文永不落日志(发送服务 app/services/aliyun_sms.py)
    aliyun_sms_ak: str | None = Field(None, description="阿里云 AccessKey ID(需 dysms:SendSms)")
    aliyun_sms_sk: str | None = Field(None, description="阿里云 AccessKey Secret(仅存 .env,不进 git)")
    aliyun_sms_sign_name: str | None = Field(
        None, description="已过审短信签名,如「成都讨喜未来文化传媒」")
    # 模板两码(2026-11-20 已过审走默认值,留 env 口子防换模板;变量 ${code} 约束
    # 「数字+字母组合或仅字母」→ 验证码必须含字母,不能纯数字,方案钉子 6)
    aliyun_sms_template_bind: str = Field(
        "SMS_512538915", description="绑定/换绑验证码模板(已过审)")
    aliyun_sms_template_reset: str = Field(
        "SMS_512523885", description="忘记密码验证码模板(已过审)")

    # 验证码/频控参数(默认值可被 .env 覆盖,便于不动代码调余量;D6/D7;方案 §5.5)
    sms_code_ttl_seconds: int = Field(900, description="验证码有效期;需求 15 分钟")
    sms_send_cooldown_seconds: int = Field(120, description="同号同场景发送冷却;需求 2 分钟一条")
    sms_daily_per_phone: int = Field(10, description="同号同场景每日发送上限(UTC+8 当日)")
    sms_bind_user_hourly: int = Field(10, description="bind 场景每用户每小时发送上限")
    # 内网全员同一出口 IP,reset 场景 IP 配额取宽松值防误伤办公并发(D6,env 可调)
    sms_reset_ip_hourly: int = Field(20, description="reset 场景每 IP 每小时发送上限")
    sms_code_max_attempts: int = Field(5, description="单验证码最大错误尝试次数,超限作废(D7)")

    @property
    def aliyun_sms_enabled(self) -> bool:
        """ak + sk + 签名齐备才算启用;模板两码有默认值不参与判定(D17,照 smtp_enabled 开关模式)。

        未启用时 lifespan 不构造短信服务(app.state.sms = None),
        相关端点统一 503「短信服务未配置」,前端入口常驻不隐藏。
        """
        return bool(self.aliyun_sms_ak and self.aliyun_sms_sk and self.aliyun_sms_sign_name)

    # ─── iOS APNs 系统推送(2026-12-04;token-based .p8 直连)────────────────────
    # 四项凭证齐备才启用;未配置 = 全链路 no-op(send_to_user 直接返回 0,
    # 不构造 client,零报错语义对齐 smtp_enabled / aliyun_sms_enabled)。
    # 凭证不进仓库(D11 同款):.p8 私钥只进服务器 .env + 本地 scripts/env/
    # apns.env(gitignored),以整文件内容的单行 base64 注入(APNS_KEY_P8_B64)。
    apns_key_id: str | None = Field(None, description="APNs AuthKey 的 Key ID(Apple 后台)")
    apns_team_id: str | None = Field(None, description="Apple Developer Team ID")
    apns_bundle_id: str | None = Field(None, description="App Bundle ID(即 APNs topic)")
    apns_key_p8_b64: str | None = Field(
        None, description=".p8 私钥整文件内容的单行 base64(密钥只进 .env 不进 git)")
    # dev 服务器/开发证书包 = true(api.development.push.apple.com);
    # App Store / TestFlight 正式包 = false(api.push.apple.com)。
    # sandbox 与 production 的 device token 不同,token 表混存无碍(env 开关隔离发送)
    apns_use_sandbox: bool = Field(False, description="true = 连 APNs sandbox(dev 包)")

    @property
    def apns_enabled(self) -> bool:
        """key_id + team_id + bundle_id + 私钥四项齐备才算启用(照 smtp_enabled 开关模式)。

        未启用时推送链路全 no-op:send_to_user 直接返回 0,设备 token 照常
        上报落库(先攒设备,凭证到位即生效,无须重装 App)。
        """
        return bool(
            self.apns_key_id and self.apns_team_id and self.apns_bundle_id and self.apns_key_p8_b64
        )

    # ─── 成员认领来源配置(2026-12-07 member-claim 方案 §4.1.2)────────────────
    # 允许被组长认领的「原创建人」登录名白名单(逗号分隔,忽略大小写,默认 "evan")。
    # 按 func.lower(User.username).in_(...) 查出对应 user_id 集合(兼容存量 evan/Evan
    # 大小写共存对,严禁 scalar_one_or_none)。D2 已拍板:created_by IS NULL 的无源
    # 历史账号不开放认领,只认白名单内创建人。
    claimable_creator_usernames: str = Field(
        "evan",
        description="逗号分隔的登录名列表(忽略大小写);其创建的账号允许被授权组长认领",
    )

    @property
    def claimable_creator_username_list(self) -> list[str]:
        """白名单解析:逗号拆分 → strip → lower → 去空项(lower 与登录比对口径一致)。"""
        return [
            part.strip().lower()
            for part in self.claimable_creator_usernames.split(",")
            if part.strip()
        ]


# 单例(import 时 lazy 创建)
_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()  # type: ignore[call-arg]
    return _settings
