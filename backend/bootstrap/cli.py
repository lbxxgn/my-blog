"""``flask`` CLI 命令。"""

import click

__all__ = ['register_cli_commands']


def register_cli_commands(app):
    from backend.bootstrap.admin_user import create_admin_user
    from backend.models import init_db

    @app.cli.command()
    def init():
        """Initialize the database and create admin user"""
        init_db()
        create_admin_user()
        print("Database initialized successfully")

    @app.cli.command('weekly-review')
    def weekly_review_command():
        """为「所有开启了 AI 的用户」生成每周回顾（无则退为第一个 admin 用户）

        适合 crontab 定时调用，例如每周一早上：
            0 9 * * 1 cd /path/to/my-blog && .venv/bin/flask --app backend/app.py weekly-review
        """
        from backend.models import get_db_context
        from backend.services.weekly_review import generate_weekly_review

        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT id, username FROM users
                WHERE ai_tag_generation_enabled = 1
                  AND ai_api_key IS NOT NULL AND ai_api_key != ''
                ORDER BY id
            ''')
            users = [dict(r) for r in cursor.fetchall()]
            if not users:
                # 没有启用 AI 的用户时，退而为第一个 admin 生成（会自动降级为纯统计版）
                cursor.execute("SELECT id, username FROM users WHERE role = 'admin' ORDER BY id LIMIT 1")
                users = [dict(r) for r in cursor.fetchall()]

            if not users:
                print('没有可生成回顾的用户')
                return

            for user in users:
                try:
                    result = generate_weekly_review(user['id'])
                    if result.get('exists'):
                        print(f"[{user['username']}] 本周回顾已存在: {result['title']} ({result['url']})")
                    elif result.get('success'):
                        mode = 'AI' if result.get('ai_used') else '统计'
                        print(f"[{user['username']}] 已生成（{mode}版）: {result['title']} ({result['url']})")
                    else:
                        print(f"[{user['username']}] 生成失败: {result.get('error')}")
                except Exception as e:
                    print(f"[{user['username']}] 生成异常: {e}")

    @app.cli.command('companion-proactive')
    def companion_proactive_command():
        """检查是否有到期的低频伴侣回看/续聊需要发进对话（内部有 3 天间隔、14 天话题冷却与夜间安静时段）。

        通常拉取首页对话时会自动异步触发，无需额外配置；若想用 crontab 兜底，可每小时执行一次：
            15 * * * * cd /path/to/my-blog && .venv/bin/flask --app backend/app.py companion-proactive
        """
        from backend.models import get_db_context
        from backend.services.companion_living import run_proactive_check

        with get_db_context() as conn:
            rows = conn.execute(
                '''
                SELECT cs.user_id FROM companion_settings cs
                JOIN users u ON u.id = cs.user_id
                WHERE cs.enabled = 1 AND cs.proactive_enabled = 1
                  AND u.ai_tag_generation_enabled = 1
                  AND u.ai_api_key IS NOT NULL AND u.ai_api_key != ''
                ORDER BY cs.user_id
                '''
            ).fetchall()
        if not rows:
            print('没有开启伴侣低频主动回看且已配置 AI 的用户')
            return
        for row in rows:
            user_id = row['user_id']
            try:
                result = run_proactive_check(user_id)
                if result.get('sent'):
                    print(f"[user {user_id}] 已发送主动消息: {result['trigger_kind']} -> {result['topic_key']}")
                else:
                    print(f"[user {user_id}] 保持沉默: {result.get('reason')}")
            except Exception as exc:
                print(f"[user {user_id}] 检查失败: {exc}")

    @app.cli.command('prune-logs')
    @click.option('--dry-run', is_flag=True, help='只列出将被删除的文件，不实际删除')
    def prune_logs_command(dry_run):
        """按保留策略清理 logs/ 下过期的轮转日志"""
        from backend.logger import (
            cleanup_logs, cleanup_on_startup_enabled, get_log_retention_policy,
        )

        print('日志保留策略：')
        for name, days in get_log_retention_policy().items():
            print(f'  {name}: {days} 天')

        if dry_run and cleanup_on_startup_enabled():
            print('提示：应用启动时已清理过一次；如需完整预览，'
                  '请设置 LOG_CLEANUP_ON_STARTUP=0 后再运行。')

        expired = cleanup_logs(dry_run=dry_run)
        if not expired:
            print('没有需要清理的日志')
            return

        verb = '将删除' if dry_run else '已删除'
        print(f'{verb} {len(expired)} 个文件：')
        for path in expired:
            print(f'  {path}')

    @app.cli.command('generate-api-key')
    @click.option('--username', required=True, help='要生成 API Key 的用户名')
    def generate_api_key_command(username):
        """为用户生成扩展/开放 API 使用的 API Key（明文仅显示一次）。"""
        from backend.services.api_keys import ApiKeyUserError, issue_api_key_for_username

        try:
            result = issue_api_key_for_username(username)
        except ApiKeyUserError as exc:
            raise click.ClickException(str(exc)) from exc

        click.echo(f"已为 {result['username']} 生成 API Key（请立即保存，明文仅显示一次）：")
        click.echo(result['api_key'])
