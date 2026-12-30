"""upgrade.sh 与 systemd 协同的回归测试（不触碰真实服务/端口，通过假命令隔离）。"""

import os
import shlex
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
UPGRADE_SCRIPT = PROJECT_ROOT / 'scripts' / 'upgrade.sh'

SYSTEMCTL_STUB = r'''#!/usr/bin/env bash
echo "$@" >> "$FAKE_DIR/systemctl.log"
cmd="$1"
case "$cmd" in
  cat)
    [ "$(cat "$FAKE_DIR/unit_exists" 2>/dev/null)" = "1" ] && exit 0 || exit 1
    ;;
  stop)
    echo 0 > "$FAKE_DIR/active"
    if [ "$(cat "$FAKE_DIR/stop_leaves_port" 2>/dev/null)" != "1" ]; then
      : > "$FAKE_DIR/port_pids"
    fi
    exit 0
    ;;
  restart)
    if [ -f "$FAKE_DIR/start_fails" ]; then
      echo 0 > "$FAKE_DIR/active"
    else
      echo 1 > "$FAKE_DIR/active"
      echo 99999 > "$FAKE_DIR/port_pids"
    fi
    exit 0
    ;;
  is-active)
    [ "$(cat "$FAKE_DIR/active" 2>/dev/null)" = "1" ] && exit 0 || exit 3
    ;;
  reset-failed)
    exit 0
    ;;
esac
exit 0
'''

LSOF_STUB = r'''#!/usr/bin/env bash
echo "$@" >> "$FAKE_DIR/lsof_calls.log"
if [ -s "$FAKE_DIR/port_pids" ]; then
  cat "$FAKE_DIR/port_pids"
  exit 0
fi
exit 1
'''

CURL_STUB = r'''#!/usr/bin/env bash
echo 200
exit 0
'''


@pytest.fixture
def upgrade_env(tmp_path):
    bin_dir = tmp_path / 'bin'
    fake_dir = tmp_path / 'fake'
    bin_dir.mkdir()
    fake_dir.mkdir()

    real_sleep = shutil.which('sleep')
    nohup_fast_stub = f'''#!/usr/bin/env bash
echo "NOHUP CALLED: $@" >> "$FAKE_DIR/nohup.log"
exec {real_sleep} 2
'''
    scripts = {
        'systemctl': SYSTEMCTL_STUB,
        'lsof': LSOF_STUB,
        'nohup': nohup_fast_stub,
        'curl': CURL_STUB,
        'journalctl': '#!/usr/bin/env bash\nexit 0\n',
        'sleep': f'#!/usr/bin/env bash\nexec {real_sleep} 0.25\n',
        'gunicorn': '#!/usr/bin/env bash\nexit 0\n',
    }
    for name, content in scripts.items():
        p = bin_dir / name
        p.write_text(content, encoding='utf-8')
        p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    (fake_dir / 'unit_exists').write_text('1')
    (fake_dir / 'active').write_text('1')
    (fake_dir / 'port_pids').write_text('')
    (fake_dir / 'upgrade.log').touch()

    env = os.environ.copy()
    env['PATH'] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    env['FAKE_DIR'] = str(fake_dir)
    env['BACKUP_DIR'] = str(tmp_path / 'backup')
    env['LOG_FILE'] = str(fake_dir / 'upgrade.log')
    work_dir = tmp_path / 'work_cwd'
    work_dir.mkdir()
    env['WORK_CWD'] = str(work_dir)
    # 默认指向无 .venv 的目录，确保测试不依赖仓库根是否恰好存在 .venv（CI 干净检出无 .venv）
    env['VENV_DIR'] = str(tmp_path / 'no_such_venv')
    return env, fake_dir


def run_functions(env, body):
    backup_dir = shlex.quote(env['BACKUP_DIR'])
    cmd = f'''
source {shlex.quote(str(UPGRADE_SCRIPT))}
trap - ERR
set +e
BACKUP_DIR={backup_dir}
export BACKUP_DIR
mkdir -p "$BACKUP_DIR"
{body}
'''
    return subprocess.run(
        ['bash', '-c', cmd],
        cwd=env.get('WORK_CWD', str(PROJECT_ROOT)),
        env=env,
        capture_output=True,
        text=True,
        errors='replace',
        timeout=60,
    )


def test_stop_uses_systemctl_stop_for_unit(upgrade_env):
    env, fake = upgrade_env
    (fake / 'port_pids').write_text('99998\n')

    proc = run_functions(env, 'stop_application; echo "RC=$?"')

    assert 'RC=0' in proc.stdout, proc.stdout + proc.stderr
    calls = (fake / 'systemctl.log').read_text()
    assert 'stop simple-blog' in calls
    assert not (fake / 'nohup.log').exists()


def test_start_restarts_systemd_even_when_inactive_or_failed(upgrade_env):
    """复现线上故障：服务非 active（activating/failed）时必须走 systemctl restart，不能 nohup 另起进程。"""
    env, fake = upgrade_env
    (fake / 'active').write_text('0')

    proc = run_functions(env, 'start_application; echo "APP=$APP_PID RC=$?"')

    assert 'RC=0' in proc.stdout and 'APP=systemd:simple-blog' in proc.stdout, proc.stdout + proc.stderr
    calls = (fake / 'systemctl.log').read_text()
    assert 'reset-failed simple-blog' in calls
    assert 'restart simple-blog' in calls
    assert not (fake / 'nohup.log').exists()


def test_start_clears_start_limit_lock(upgrade_env):
    env, fake = upgrade_env
    (fake / 'active').write_text('0')

    run_functions(env, 'start_application')
    lines = (fake / 'systemctl.log').read_text().splitlines()

    reset_idx = next(i for i, l in enumerate(lines) if l.startswith('reset-failed'))
    restart_idx = next(i for i, l in enumerate(lines) if l.startswith('restart'))
    assert reset_idx < restart_idx


def test_stop_does_not_kill_unrelated_process_on_port(upgrade_env):
    """端口上残留的是无关进程（命令行不属于本项目）时绝不盲目强杀。"""
    env, fake = upgrade_env
    real_sleep = shutil.which('sleep')
    orphan = subprocess.Popen([real_sleep, '30'])
    try:
        (fake / 'port_pids').write_text(f'{orphan.pid}\n')
        (fake / 'stop_leaves_port').write_text('1')

        proc = run_functions(env, 'stop_application; echo "RC=$?"')

        assert 'RC=0' in proc.stdout, proc.stdout + proc.stderr
        assert orphan.poll() is None, '无关进程被升级脚本误杀！'
        calls = (fake / 'systemctl.log').read_text().splitlines()
        assert any(l.startswith('stop ') for l in calls)
    finally:
        if orphan.poll() is None:
            orphan.kill()
            orphan.wait(timeout=5)


def test_stop_cleans_matching_project_orphan_process(upgrade_env):
    """命令行明确属于本项目（backend/app.py）的游离残留进程会被清理释放端口。"""
    env, fake = upgrade_env
    real_sleep = shutil.which('sleep')
    orphan = subprocess.Popen(['bash', '-c', f'exec -a "python3 backend/app.py" {real_sleep} 30'])
    try:
        (fake / 'port_pids').write_text(f'{orphan.pid}\n')
        (fake / 'stop_leaves_port').write_text('1')

        proc = run_functions(env, 'stop_application; echo "RC=$?"')

        assert 'RC=0' in proc.stdout, proc.stdout + proc.stderr
        deadline = time.time() + 3
        while orphan.poll() is None and time.time() < deadline:
            orphan.poll()
            time.sleep(0.05)
        assert orphan.poll() is not None, '本项目残留进程未被清理'
    finally:
        if orphan.poll() is None:
            orphan.kill()
            orphan.wait(timeout=5)


def test_verify_rejects_orphan_port_owner_when_unit_failed(upgrade_env):
    """服务 failed 但 5001 被游离进程占着时，verify 第 1 项必须报错（不再只看 lsof）。"""
    env, fake = upgrade_env
    (fake / 'active').write_text('0')
    (fake / 'port_pids').write_text('99999\n')

    proj = fake / 'proj'
    (proj / 'static').mkdir(parents=True)
    (proj / 'static' / 'manifest.json').write_text('{"x": 1}', encoding='utf-8')
    for rel in (
        'static/js/shortcuts.js',
        'static/js/draft-sync.js',
        'backend/models/draft.py',
        'backend/routes/drafts.py',
        'backend/tasks/image_optimization_task.py',
    ):
        p = proj / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()

    body = (
        f'PROJECT_ROOT={shlex.quote(str(proj))}\n'
        'export PROJECT_ROOT\n'
        'python3() { echo 2; }\n'
        'verify_upgrade; echo "RC=$?"'
    )
    proc = run_functions(env, body)

    assert 'RC=1' in proc.stdout, proc.stdout + proc.stderr
    assert 'systemd 服务未处于 active' in proc.stdout
    assert '发现 1 个问题' in proc.stdout


def test_no_unit_falls_back_to_gunicorn_nohup_branch(upgrade_env):
    """无 systemd 单元时回退启动生产 gunicorn（不写 /tmp/flask.log、不起开发服务器），走健康检查。"""
    env, fake = upgrade_env
    (fake / 'unit_exists').write_text('0')

    proc = run_functions(env, 'start_application; echo "RC=$?"')

    assert 'RC=0' in proc.stdout, f'无 systemd 回退失败: {proc.stdout} {proc.stderr}'
    assert (fake / 'nohup.log').exists(), '未进入 nohup 回退分支'
    nohup_calls = (fake / 'nohup.log').read_text(encoding='utf-8')
    assert 'gunicorn' in nohup_calls and 'backend.app:app' in nohup_calls, nohup_calls
    assert 'backend/app.py' not in nohup_calls
    assert '.venv/bin/activate' not in proc.stderr, f'不应尝试 source 不存在的 .venv: {proc.stderr}'
    calls = (fake / 'systemctl.log').read_text()
    assert 'restart simple-blog' not in calls


def test_start_application_prefers_venv_gunicorn_and_chdir(upgrade_env, tmp_path):
    """存在 .venv/bin/gunicorn 时优先使用虚拟环境内二进制，并用 --chdir 指定项目根。"""
    env, fake = upgrade_env
    (fake / 'unit_exists').write_text('0')
    fake_venv = tmp_path / 'custom_venv'
    (fake_venv / 'bin').mkdir(parents=True)
    venv_gunicorn = fake_venv / 'bin' / 'gunicorn'
    venv_gunicorn.write_text('#!/usr/bin/env bash\nexit 0\n', encoding='utf-8')
    venv_gunicorn.chmod(0o755)

    body = f'export VENV_DIR={shlex.quote(str(fake_venv))}\nstart_application; echo "RC=$?"'
    proc = run_functions(env, body)

    assert 'RC=0' in proc.stdout, proc.stdout + proc.stderr
    nohup_calls = (fake / 'nohup.log').read_text(encoding='utf-8')
    assert str(venv_gunicorn) in nohup_calls
    assert f'--chdir {PROJECT_ROOT}' in nohup_calls


def test_start_application_fails_cleanly_when_no_gunicorn_anywhere(upgrade_env):
    """虚拟环境与 PATH 都找不到 gunicorn 时返回非零而不是启动失败命令。"""
    env, fake = upgrade_env
    (fake / 'unit_exists').write_text('0')
    core_bin = Path(env['BACKUP_DIR']).parent / 'core_bin'
    core_bin.mkdir(parents=True, exist_ok=True)
    for d in os.defpath.split(os.pathsep):
        d_path = Path(d)
        if not d_path.is_dir():
            continue
        for entry in d_path.iterdir():
            if entry.name == 'gunicorn':
                continue
            link = core_bin / entry.name
            if not link.exists():
                try:
                    link.symlink_to(entry)
                except OSError:
                    pass
    # 链接测试桩，但不链接 gunicorn
    for stub in ('systemctl', 'lsof', 'nohup', 'curl', 'sleep', 'journalctl'):
        src = Path(env['PATH'].split(os.pathsep)[0]) / stub
        link = core_bin / stub
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to(src)
    assert shutil.which('gunicorn', path=str(core_bin)) is None
    env['PATH'] = str(core_bin)

    proc = run_functions(env, 'start_application; echo "RC=$?"')
    assert 'RC=1' in proc.stdout, proc.stdout + proc.stderr
    assert not (fake / 'nohup.log').exists()



def test_cleanup_old_upgrade_backups_keeps_latest_n(upgrade_env):
    env, fake = upgrade_env
    proj = fake / 'proj'
    backups_dir = proj / 'backups'
    backups_dir.mkdir(parents=True)
    for i in range(8):
        d = backups_dir / f'upgrade_2026120{i + 1}_000000'
        d.mkdir()
        # 明确设置递增 mtime，避免文件名排序与 ls -t 差异
        ts = 1700000000 + i * 1000
        os.utime(d, (ts, ts))

    current = backups_dir / 'upgrade_20261208_000000'
    proc = run_functions(
        env,
        f'PROJECT_ROOT={shlex.quote(str(proj))}\n'
        f'BACKUP_DIR={shlex.quote(str(current))}\n'
        'export UPGRADE_BACKUP_RETENTION=5\n'
        'cleanup_old_upgrade_backups; echo "RC=$?"',
    )

    assert 'RC=0' in proc.stdout, proc.stdout + proc.stderr
    remaining = sorted(p.name for p in backups_dir.iterdir())
    assert remaining == [
        'upgrade_20261204_000000',
        'upgrade_20261205_000000',
        'upgrade_20261206_000000',
        'upgrade_20261207_000000',
        'upgrade_20261208_000000',
    ]


def test_cleanup_never_deletes_current_backup_dir(upgrade_env):
    env, fake = upgrade_env
    proj = fake / 'proj'
    backups_dir = proj / 'backups'
    backups_dir.mkdir(parents=True)
    # 当前目录故意设为最旧的 mtime，验证 guard 依然不删它
    old_current = backups_dir / 'upgrade_20260101_000000'
    old_current.mkdir()
    os.utime(old_current, (1, 1))
    newer = backups_dir / 'upgrade_20261201_000000'
    newer.mkdir()

    run_functions(
        env,
        f'PROJECT_ROOT={shlex.quote(str(proj))}\n'
        f'BACKUP_DIR={shlex.quote(str(old_current))}\n'
        'export UPGRADE_BACKUP_RETENTION=1\n'
        'cleanup_old_upgrade_backups',
    )

    assert old_current.exists(), '当前 BACKUP_DIR 被误删'
    assert newer.exists(), '最新 1 个备份目录被误删'


def test_stop_and_verify_use_configured_port_not_hardcoded_5001(upgrade_env):
    """自定义 APP_PORT/PORT 时，lsof 端口检查使用对应端口而非写死 5001。"""
    env, fake = upgrade_env
    (fake / 'active').write_text('0')

    body = (
        'export APP_PORT=5188\n'
        'stop_application; echo "STOP_RC=$?"\n'
        'python3() { echo 2; }\n'
        'verify_upgrade; echo "VERIFY_RC=$?"'
    )
    proc = run_functions(env, body)

    assert 'STOP_RC=0' in proc.stdout, proc.stdout + proc.stderr
    assert 'VERIFY_RC=1' in proc.stdout  # systemd active=0 仍应报错
    assert '端口5188' in proc.stdout
    lsof_calls = (fake / 'lsof_calls.log').read_text(encoding='utf-8')
    assert '-ti:5188' in lsof_calls
    assert '-ti:5001' not in lsof_calls


def test_backup_database_preserves_wal_committed_data_on_custom_path(upgrade_env, tmp_path):
    """P0-2 核心回归：自定义 DATABASE_URL 且数据仍在 WAL 中时，在线备份必须完整包含已提交行。"""
    import sqlite3

    env, fake = upgrade_env
    db_file = tmp_path / 'custom_prod.db'
    conn = sqlite3.connect(str(db_file))
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)')
    conn.execute("INSERT INTO notes (body) VALUES ('base-row')")
    conn.commit()
    conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    # 写入尚未合并回主 .db 文件的最新事务，保留 -wal 文件
    conn.execute("INSERT INTO notes (body) VALUES ('wal-only-1')")
    conn.execute("INSERT INTO notes (body) VALUES ('wal-only-2')")
    conn.commit()
    assert Path(str(db_file) + '-wal').exists(), '测试前提：WAL 文件应存在'

    backup_dir = tmp_path / 'upgrade_backup'
    body = (
        f'export DATABASE_URL="sqlite:///{db_file}"\n'
        f'BACKUP_DIR={shlex.quote(str(backup_dir))}\n'
        'export BACKUP_DIR\n'
        'backup_database; echo "RC=$?"'
    )
    try:
        proc = run_functions(env, body)
        assert 'RC=0' in proc.stdout, proc.stdout + proc.stderr
        snap = backup_dir / 'simple_blog.db'
        assert snap.exists(), '未生成数据库快照文件'
        sc = sqlite3.connect(str(snap))
        try:
            rows = sorted(r[0] for r in sc.execute('SELECT body FROM notes').fetchall())
            ok = sc.execute('PRAGMA quick_check').fetchone()[0]
        finally:
            sc.close()
        assert rows == ['base-row', 'wal-only-1', 'wal-only-2'], f'备份丢失 WAL 数据: {rows}'
        assert ok == 'ok'
    finally:
        conn.close()


def test_backup_database_aborts_when_database_missing(upgrade_env, tmp_path):
    """数据库文件不存在时备份函数必须返回非零，保证主流程不会无备份继续迁移。"""
    env, fake = upgrade_env
    missing = tmp_path / 'nonexistent.db'
    body = (
        f'export DATABASE_URL="sqlite:///{missing}"\n'
        'backup_database; echo "RC=$?"'
    )
    proc = run_functions(env, body)

    assert 'RC=0' not in proc.stdout
    assert 'RC=1' in proc.stdout or 'RC=' in proc.stdout
    rc_lines = [l for l in proc.stdout.splitlines() if l.startswith('RC=')]
    assert rc_lines and rc_lines[-1] != 'RC=0', proc.stdout


def test_upgrade_script_removes_obsolete_text_and_blind_kill(upgrade_env):
    text = UPGRADE_SCRIPT.read_text(encoding='utf-8')
    assert 'UX Enhancement' not in text
    assert 'Ctrl+N' not in text
    assert '/tmp/flask.log' not in text
    assert 'xargs' not in text
    assert 'stop_application || exit 1' in text
    assert 'stop_application || true' not in text
    assert 'stop_application || exit 1' in text.split('main() {', 1)[1]
