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
        cwd=PROJECT_ROOT,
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


def test_stop_cleans_stray_orphan_left_on_port(upgrade_env):
    """systemctl stop 后仍残留的非托管进程（如旧脚本 nohup 进程）应被清理释放端口。"""
    env, fake = upgrade_env
    real_sleep = shutil.which('sleep')
    orphan = subprocess.Popen([real_sleep, '30'])
    try:
        (fake / 'port_pids').write_text(f'{orphan.pid}\n')
        (fake / 'stop_leaves_port').write_text('1')

        proc = run_functions(env, 'stop_application; echo "RC=$?"')
        deadline = time.time() + 3
        while orphan.poll() is None and time.time() < deadline:
            time.sleep(0.05)

        assert 'RC=0' in proc.stdout, proc.stdout + proc.stderr
        assert orphan.poll() is not None, '游离占用进程未被清理'
        calls = (fake / 'systemctl.log').read_text().splitlines()
        assert any(l.startswith('stop ') for l in calls)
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


def test_no_unit_falls_back_to_nohup_branch(upgrade_env):
    """无 systemd 单元时才允许回退 nohup（用假 nohup 拦截，不真起 python）。"""
    env, fake = upgrade_env
    (fake / 'unit_exists').write_text('0')
    flask_log = Path('/tmp/flask.log')
    before = flask_log.read_bytes() if flask_log.exists() else None

    try:
        proc = run_functions(env, 'export ADMIN_PASSWORD="TestPass12345"; start_application')

        assert (fake / 'nohup.log').exists(), f'未进入 nohup 回退分支: {proc.stdout} {proc.stderr}'
        calls = (fake / 'systemctl.log').read_text()
        assert 'restart simple-blog' not in calls
    finally:
        if flask_log.exists():
            if before is None:
                flask_log.unlink(missing_ok=True)
            elif flask_log.read_bytes() != before:
                flask_log.write_bytes(before)


def test_sh_invocation_reexecs_with_bash(upgrade_env, tmp_path):
    """用 sh 执行 upgrade.sh / verify_upgrade.sh 应在解析 bash 专有语法前自动改用 bash。"""
    env, fake = upgrade_env
    bin_dir = Path(env['PATH'].split(os.pathsep)[0])
    real_bash = shutil.which('bash') or '/bin/bash'
    bash_stub = bin_dir / 'bash'
    bash_stub.write_text(
        f'#!{real_bash}\necho "REEXEC:$0:$@" >> "$FAKE_DIR/reexec.log"\nexit 0\n',
        encoding='utf-8',
    )
    bash_stub.chmod(0o755)

    shells = ['/bin/sh']
    if Path('/bin/dash').exists():
        shells.append('/bin/dash')

    for name in ('upgrade.sh', 'verify_upgrade.sh'):
        src = PROJECT_ROOT / 'scripts' / name
        dst = tmp_path / name
        dst.write_text(src.read_text(encoding='utf-8'), encoding='utf-8')

        for sh_bin in shells:
            if (fake / 'reexec.log').exists():
                (fake / 'reexec.log').unlink()

            proc = subprocess.run([sh_bin, str(dst), '--flag'], env=env, capture_output=True, text=True, timeout=10)
            assert proc.returncode == 0, proc.stderr
            log = (fake / 'reexec.log').read_text(encoding='utf-8')
            assert log.strip() == f'REEXEC:{bash_stub}:{dst} --flag'

        if name == 'upgrade.sh':
            (fake / 'reexec.log').unlink()
            proc2 = subprocess.run(
                [real_bash, '-c', f'source {shlex.quote(str(dst))} && echo SOURCED_OK'],
                env=env, capture_output=True, text=True, timeout=10,
            )
            assert 'SOURCED_OK' in proc2.stdout, proc2.stderr
            assert not (fake / 'reexec.log').exists()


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
