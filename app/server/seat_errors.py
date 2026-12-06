"""Public labels and trusted account attribution for SeAT integration errors."""

from typing import Any


ADMIN_OPERATIONS = {
    "settings.read": "读取接入设置",
    "settings.update": "保存接入设置",
    "token.copy": "复制服务令牌",
    "activity.read": "读取接入日志",
    "usage.read": "读取客户端用量",
}

OPERATIONS = {
    **ADMIN_OPERATIONS,
    "keys.create": "签发客户端密钥",
    "keys.revoke": "撤销客户端密钥",
    "nicknames.sync": "同步账号昵称",
    "consumption.read": "读取预警收费设置",
    "consumption.update": "更新预警收费设置",
    "contributions.read": "读取监控贡献",
    "client_usage.read": "导出客户端用量",
}

AUTH_FAILURES = {
    "authentication_required": "需要登录",
    "invalid_session": "登录会话已失效",
    "invalid_api_key": "客户端密钥无效",
    "service_key_scope_denied": "服务密钥没有此权限",
    "forbidden": "没有管理员权限",
    "admin_session_required": "需要管理员登录会话",
    "invalid_csrf_token": "会话校验失败",
    "user_disabled": "账号已停用",
    "seat_permission_denied": "SeAT 密钥没有此权限",
    "local_client_permission_denied": "客户端密钥没有此权限",
    "seat_integration_disabled": "SeAT 接入未启用",
    "seat_integration_unauthorized": "服务令牌缺失或无效",
}

REASONS = {
    **AUTH_FAILURES,
    "seat_settings_conflict": "设置版本冲突，请刷新后重试",
    "operation_conflict": "操作编号已用于其他请求",
    "seat_token_required": "尚未配置服务令牌",
    "seat_token_save_failed": "服务令牌保存失败",
    "seat_token_copy_pending": "等待 SeAT 成功鉴权后再复制",
    "seat_requires_auth": "需要启用强制鉴权",
    "invalid_seat_token": "服务令牌格式无效",
    "invalid_seat_settings": "接入设置参数无效",
    "invalid_seat_accounts": "账号昵称数据无效",
    "invalid_cursor": "分页游标无效",
    "invalid_request": "请求参数无效",
    "invalid_enabled": "收费开关参数无效",
    "invalid_operation_id": "操作编号无效",
    "invalid_key_id": "密钥编号无效",
    "invalid_account_id": "账号编号无效",
    "invalid_name": "密钥名称无效",
    "invalid_permissions": "密钥权限无效",
    "invalid_protocol_version": "协议版本不受支持",
    "invalid_key_prefix": "密钥前缀无效",
    "invalid_key_hash": "密钥摘要无效",
    "seat_key_not_found": "未找到对应的客户端密钥",
    "billing_storage_error": "收费数据读写失败",
    "billing_storage_unavailable": "收费数据存储不可用",
    "integration_storage_error": "接入数据读写失败",
    "integration_storage_unavailable": "接入数据存储不可用",
    "request_failed": "操作失败",
}


def error_account_name(
    connection: Any, operation: str, reason: str, actor_user_id: str | None,
    key_id: str | None, account_id: str | None,
) -> str | None:
    if operation in ADMIN_OPERATIONS:
        # Only the authenticated browser session may supply this ID. A valid
        # session still identifies the user when authorization or CSRF fails.
        if not actor_user_id or reason in {
            "authentication_required", "invalid_session", "invalid_api_key", "user_disabled",
        }:
            return None
        row = connection.execute(
            "SELECT username AS name FROM auth_users WHERE user_id = ?", (actor_user_id,),
        ).fetchone()
    elif reason in AUTH_FAILURES:
        return None
    elif operation == "keys.create" and account_id:
        # An attempted issuance can fail before its key exists. Resolve the
        # known account only if the requested key does not belong to anyone else.
        row = connection.execute(
            """
            SELECT COALESCE(NULLIF(names.nickname, ''), 'seat:' || target.account_id) AS name
            FROM (SELECT CAST(? AS TEXT) AS account_id) AS target
            LEFT JOIN seat_account_nicknames AS names ON names.account_id = target.account_id
            WHERE (names.account_id IS NOT NULL OR EXISTS (
                SELECT 1 FROM seat_integration_keys WHERE account_id = target.account_id
            )) AND NOT EXISTS (
                SELECT 1 FROM seat_integration_keys WHERE key_id = ? AND account_id <> target.account_id
            )
            """,
            (account_id, key_id),
        ).fetchone()
    elif key_id or account_id:
        # Identifiers from failed requests must resolve to an existing owner.
        filters, params = [], []
        if key_id:
            filters.append("keys.key_id = ?")
            params.append(key_id)
        if account_id:
            filters.append("keys.account_id = ?")
            params.append(account_id)
        row = connection.execute(
            """
            SELECT COALESCE(NULLIF(names.nickname, ''), 'seat:' || NULLIF(keys.account_id, '')) AS name
            FROM seat_integration_keys AS keys
            LEFT JOIN seat_account_nicknames AS names ON names.account_id = keys.account_id
            WHERE """ + " AND ".join(filters) + " LIMIT 1",
            tuple(params),
        ).fetchone()
    else:
        return None
    return row["name"] if row else None
