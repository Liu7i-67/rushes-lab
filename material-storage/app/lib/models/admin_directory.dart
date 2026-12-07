/// 管理后台目录域出参契约(B8;api/app/routers/directory.py 实码):
/// 用户列表/建号(一次性临时密码)/详情/组列表(五组级 flag)/组成员。
library;

/// DirectoryUserOut(用户列表行;login_locked 仅 user 维度回显,W1;
/// createdByName = 账号创建人姓名,存量回填无来源时 NULL → UI 显示「—」)。
class DirectoryUser {
  DirectoryUser({
    required this.id,
    required this.username,
    required this.name,
    required this.email,
    required this.isActive,
    required this.mustChangePassword,
    required this.createdAt,
    this.resignedAt,
    this.loginLocked = false,
    this.createdByName,
    this.createdBy,
  });

  factory DirectoryUser.fromJson(Map<String, dynamic> j) => DirectoryUser(
    id: j['id'] as String,
    username: j['username'] as String?,
    name: (j['name'] ?? '') as String,
    email: j['email'] as String?,
    isActive: (j['is_active'] ?? false) as bool,
    mustChangePassword: (j['must_change_password'] ?? false) as bool,
    createdAt: (j['created_at'] ?? '') as String,
    resignedAt: j['resigned_at'] as String?,
    loginLocked: (j['login_locked'] ?? false) as bool,
    createdByName: j['created_by_name'] as String?,
    createdBy: j['created_by'] as String?,
  );

  final String id;
  final String? username;
  final String name;
  final String? email;
  final bool isActive;
  final bool mustChangePassword;
  final String createdAt;
  final String? resignedAt;

  /// 连续登录失败触发的 user 维度锁定(仅回显;IP 维度不在此列)。
  final bool loginLocked;

  /// 账号创建人姓名(users.created_by → 姓名批量回显;NULL = 无来源,UI 显示「—」)。
  final String? createdByName;

  /// 账号创建人 id(users.created_by UUID;2026-12-07 认领/改创建人方案出参
  /// 扩展,详情/PATCH/认领出参携带;NULL = 无源历史账号)。
  final String? createdBy;
}

/// DirectoryUsersPageOut(分页包装;total=同条件 count 不含 limit/offset)。
class DirectoryUsersPage {
  DirectoryUsersPage({required this.items, required this.total});

  factory DirectoryUsersPage.fromJson(Map<String, dynamic> j) =>
      DirectoryUsersPage(
        items: ((j['items'] ?? const []) as List)
            .map((e) => DirectoryUser.fromJson(e as Map<String, dynamic>))
            .toList(),
        total: (j['total'] ?? 0) as int,
      );

  final List<DirectoryUser> items;
  final int total;
}

/// UserCreateOut(建号 201 响应;temporary_password 只回显这一次,
/// 不落 audit/log——展示后不持有)。
class DirectoryUserCreated extends DirectoryUser {
  DirectoryUserCreated({
    required super.id,
    required super.username,
    required super.name,
    required super.email,
    required super.isActive,
    required super.mustChangePassword,
    required super.createdAt,
    super.resignedAt,
    super.loginLocked,
    super.createdByName,
    super.createdBy,
    required this.temporaryPassword,
  });

  factory DirectoryUserCreated.fromJson(Map<String, dynamic> j) =>
      DirectoryUserCreated(
        id: j['id'] as String,
        username: j['username'] as String?,
        name: (j['name'] ?? '') as String,
        email: j['email'] as String?,
        isActive: (j['is_active'] ?? false) as bool,
        mustChangePassword: (j['must_change_password'] ?? false) as bool,
        createdAt: (j['created_at'] ?? '') as String,
        resignedAt: j['resigned_at'] as String?,
        loginLocked: (j['login_locked'] ?? false) as bool,
        createdByName: j['created_by_name'] as String?,
        createdBy: j['created_by'] as String?,
        temporaryPassword: (j['temporary_password'] ?? '') as String,
      );

  final String temporaryPassword;
}

/// DirectoryUserDetailOut(详情:基础字段 + 所属组 ids/names 同序,按组名排序)。
class DirectoryUserDetail extends DirectoryUser {
  DirectoryUserDetail({
    required super.id,
    required super.username,
    required super.name,
    required super.email,
    required super.isActive,
    required super.mustChangePassword,
    required super.createdAt,
    super.resignedAt,
    super.loginLocked,
    super.createdByName,
    super.createdBy,
    required this.groupIds,
    required this.groupNames,
  });

  factory DirectoryUserDetail.fromJson(Map<String, dynamic> j) =>
      DirectoryUserDetail(
        id: j['id'] as String,
        username: j['username'] as String?,
        name: (j['name'] ?? '') as String,
        email: j['email'] as String?,
        isActive: (j['is_active'] ?? false) as bool,
        mustChangePassword: (j['must_change_password'] ?? false) as bool,
        createdAt: (j['created_at'] ?? '') as String,
        resignedAt: j['resigned_at'] as String?,
        loginLocked: (j['login_locked'] ?? false) as bool,
        createdByName: j['created_by_name'] as String?,
        createdBy: j['created_by'] as String?,
        groupIds: ((j['group_ids'] ?? const []) as List)
            .map((e) => e as String)
            .toList(),
        groupNames: ((j['group_names'] ?? const []) as List)
            .map((e) => e as String)
            .toList(),
      );

  final List<String> groupIds;
  final List<String> groupNames;
}

/// DirectoryGroupOut(组列表行;五组级 flag 按 FGA tuple 真实态回显;
/// userCreateGroupIds = 用户模块授权目标组(空 = 未开放用户模块)。
class DirectoryGroup {
  DirectoryGroup({
    required this.id,
    required this.name,
    required this.description,
    required this.memberCount,
    required this.createdAt,
    this.canCreateProject = false,
    this.canDeleteProject = false,
    this.canManageFolderTemplates = false,
    this.canCreateArtistAccount = false,
    this.canDeleteFiles = false,
    this.userCreateGroupIds = const [],
  });

  factory DirectoryGroup.fromJson(Map<String, dynamic> j) => DirectoryGroup(
    id: j['id'] as String,
    name: (j['name'] ?? '') as String,
    description: j['description'] as String?,
    memberCount: (j['member_count'] ?? 0) as int,
    createdAt: (j['created_at'] ?? '') as String,
    canCreateProject: (j['can_create_project'] ?? false) as bool,
    canDeleteProject: (j['can_delete_project'] ?? false) as bool,
    canManageFolderTemplates:
        (j['can_manage_folder_templates'] ?? false) as bool,
    canCreateArtistAccount: (j['can_create_artist_account'] ?? false) as bool,
    canDeleteFiles: (j['can_delete_files'] ?? false) as bool,
    userCreateGroupIds: ((j['user_create_group_ids'] ?? const []) as List)
        .map((e) => e as String)
        .toList(),
  );

  final String id;
  final String name;
  final String? description;
  final int memberCount;
  final String createdAt;
  final bool canCreateProject;
  final bool canDeleteProject;
  final bool canManageFolderTemplates;
  final bool canCreateArtistAccount;
  final bool canDeleteFiles;

  /// 用户模块组级授权(2026-11-15 方案 §5.2):该组新建用户时可选择的
  /// 目标组 id 集合;非空 = 已对组开放用户模块,空 = 未授权。
  final List<String> userCreateGroupIds;
}

/// GroupMemberOut(组内成员行)。
class GroupMember {
  GroupMember({
    required this.userId,
    required this.username,
    required this.name,
    required this.email,
    required this.isActive,
  });

  factory GroupMember.fromJson(Map<String, dynamic> j) => GroupMember(
    userId: j['user_id'] as String,
    username: j['username'] as String?,
    name: (j['name'] ?? '') as String,
    email: j['email'] as String?,
    isActive: (j['is_active'] ?? false) as bool,
  );

  final String userId;
  final String? username;
  final String name;
  final String? email;
  final bool isActive;
}

/// ClaimStatus — 认领资格三态(2026-12-07 认领成员方案 §4.1.4;后端唯一真值,
/// 前端只渲染不判定):claimable 可认领 / ineligible 无法认领(组越权/系统
/// 管理员/本人/无源,D1/D2)/ alreadyClaimed 已被认领(回显当前创建人姓名)。
enum ClaimStatus { claimable, ineligible, alreadyClaimed }

/// 后端 claim_status 字符串(Literal 三态)→ 枚举;未知/缺失值回落
/// ineligible(宁严勿宽:置灰不可点,不放行不可认领态)。
ClaimStatus claimStatusFromJson(String? v) => switch (v) {
  'claimable' => ClaimStatus.claimable,
  'already_claimed' => ClaimStatus.alreadyClaimed,
  _ => ClaimStatus.ineligible,
};

/// ClaimableUserItem(认领搜索行;is_active 不过滤——停用账号也允许认领 D3;
/// createdByName 仅 already_claimed 回显,ineligible 恒 null 不泄露越权账号
/// 归属,D7)。
class ClaimableUser {
  ClaimableUser({
    required this.id,
    required this.username,
    required this.name,
    required this.isActive,
    required this.groupNames,
    required this.claimStatus,
    this.createdByName,
  });

  factory ClaimableUser.fromJson(Map<String, dynamic> j) => ClaimableUser(
    id: j['id'] as String,
    username: j['username'] as String?,
    name: (j['name'] ?? '') as String,
    isActive: (j['is_active'] ?? false) as bool,
    groupNames: ((j['group_names'] ?? const []) as List)
        .map((e) => e as String)
        .toList(),
    claimStatus: claimStatusFromJson(j['claim_status'] as String?),
    createdByName: j['created_by_name'] as String?,
  );

  final String id;
  final String? username;
  final String name;
  final bool isActive;

  /// 所属组名称列表(后端按组名排序,便于组长识别)。
  final List<String> groupNames;

  /// 认领资格三态(后端判定唯一真值)。
  final ClaimStatus claimStatus;

  /// 当前创建人姓名(仅 already_claimed 回显;NULL 显示「—」)。
  final String? createdByName;
}

/// ClaimableUsersOut(认领搜索包装;total=同条件匹配总数,> items.length 时
/// 前端提示「仅展示前 N 条,请输入更精确关键词」)。
class ClaimableUsersResult {
  ClaimableUsersResult({required this.items, required this.total});

  factory ClaimableUsersResult.fromJson(Map<String, dynamic> j) =>
      ClaimableUsersResult(
        items: ((j['items'] ?? const []) as List)
            .map((e) => ClaimableUser.fromJson(e as Map<String, dynamic>))
            .toList(),
        total: (j['total'] ?? 0) as int,
      );

  final List<ClaimableUser> items;
  final int total;
}
