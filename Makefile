SHELL := /bin/bash
PYTHON ?= $(shell if [ -x .venv/bin/python ]; then echo .venv/bin/python; else echo python3; fi)
PYTEST ?= $(PYTHON) -m pytest
IMAGE_TESTS = tests/media/test_cleanup_tool.py tests/media/test_edge_cases.py tests/media/test_processing.py
SHELL_SCRIPTS = $(shell find scripts extensions -type f -name '*.sh' | sort)
EXTENSION_JSONS = extensions/browser/manifest.json extensions/safari/manifest.json static/site.webmanifest

.PHONY: run test test-unit test-integration test-e2e test-images check lint css-check js-check extension-check coverage clean-artifacts diag-api

run:
	$(PYTHON) backend/app.py

test:
	$(PYTEST) tests/ -v

# 只跑纯单元测试（unit 标记：不依赖 DB/Flask client fixture）
test-unit:
	$(PYTEST) tests/ -q -m "not integration and not e2e"

# 只跑集成测试（integration 标记：使用 DB/Flask client fixture 或显式标记）
test-integration:
	$(PYTEST) tests/ -q -m "integration and not e2e"

# 浏览器端到端测试（需要本机 Chrome/Chromium；可用 E2E_CHROME_BIN 指定）
test-e2e:
	E2E=1 $(PYTEST) tests/e2e -v

test-images:
	$(PYTEST) -q $(IMAGE_TESTS)

# 静态检查：Python 编译/ruff（含 extensions）+ 所有 Shell 脚本语法检查
lint:
	$(PYTHON) -m compileall -q backend tests scripts extensions
	$(PYTHON) -m ruff check backend tests scripts extensions
	bash -n $(SHELL_SCRIPTS)

# 样式表检查：任何 CSS 文件都不应再出现重复选择器（见 scripts/css_clean.py）
css-check:
	$(PYTHON) scripts/css_clean.py --check static/css/*.css

# 传统前端与扩展 JS 语法检查（无打包步骤的源码也纳入门禁）
js-check:
	@command -v node >/dev/null 2>&1 || { echo "错误: js-check 需要 Node.js 22+"; exit 1; }
	@set -o pipefail; find static/js extensions -type f -name '*.js' ! -path '*/vendor/*' -print | while IFS= read -r f; do node --check "$$f" || exit 1; done
	@node --check static/sw.js

# 扩展共享代码一致性（只读检查）与扩展/PWA 清单 JSON 合法性
extension-check:
	@./scripts/sync-extensions.sh --check
	@$(PYTHON) -c "import json, sys; [json.load(open(p, encoding='utf-8')) for p in sys.argv[1:]]" $(EXTENSION_JSONS)

check: lint css-check js-check extension-check
	$(PYTEST) tests/ -q

coverage:
	COVERAGE_FILE=/tmp/simple-blog.coverage $(PYTHON) -m pytest tests/ -q \
		--cov=backend --cov-branch --cov-report=term-missing --cov-report=html \
		--cov-fail-under=40

clean-artifacts:
	rm -rf .coverage backend/.coverage .pytest_cache .ruff_cache htmlcov backend/htmlcov
	find . -path './.git' -prune -o -name '__pycache__' -type d -prune -exec rm -rf {} +
	find . -path './.git' -prune -o -name '.DS_Store' -delete

diag-api:
	$(PYTHON) scripts/diagnostics/api_perf_check.py
