#!/usr/bin/env python3
"""个人智能体定时器入口（供 crontab / systemd timer 每分钟执行一次）。

推荐 crontab（避免与 Web 内嵌守护线程重复触发也无妨，内部有原子占位去重）：
* * * * * cd /path/to/my-blog && .venv/bin/python scripts/agent_scheduler.py --once --drain
"""

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['BACKGROUND_WORKERS_DISABLED'] = '1'
os.environ.setdefault('SKIP_SECRET_KEY_CHECK', '1')

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / '.env', override=False)


def main():
    parser = argparse.ArgumentParser(description='个人智能体定时扫描（简报/提醒）')
    parser.add_argument('--once', action='store_true', help='只执行一轮扫描后退出（cron 模式）')
    parser.add_argument('--drain', action='store_true', help='扫描后同步执行当前到期的队列任务')
    parser.add_argument('--interval', type=int, default=60, help='常驻模式扫描间隔秒数（默认 60）')
    args = parser.parse_args()

    from backend.app import app
    from backend.services.agent.scheduler import run_due_and_drain_inline, tick_due_jobs

    if args.once or args.drain:
        if args.drain:
            result = run_due_and_drain_inline(app)
        else:
            with app.app_context():
                result = tick_due_jobs()
        print(result)
        return

    import time
    with app.app_context():
        while True:
            try:
                tick_due_jobs()
            except Exception as exc:
                print(f'scheduler tick error: {exc}', file=sys.stderr)
            time.sleep(max(10, args.interval))


if __name__ == '__main__':
    main()
