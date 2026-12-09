PYTHON ?= python3
VENV := .venv
BIN := $(VENV)/bin

.DEFAULT_GOAL := help

.PHONY: help env test build publish clean

help:
	@echo "make env       - 创建 .venv 并安装开发依赖"
	@echo "make test      - 运行单元测试 (不联网, 不消耗额度)"
	@echo "make test-live - 用 TINIFY_API_KEY 跑真实 API 测试 (消耗额度)"
	@echo "make build     - 构建 sdist/wheel 到 dist/"
	@echo "make publish   - 构建并上传到 PyPI (需要 TWINE_* 凭据)"
	@echo "make clean     - 清理构建产物"

$(BIN)/python:
	$(PYTHON) -m venv $(VENV)
	$(BIN)/python -m pip install -U pip

env: $(BIN)/python
	$(BIN)/python -m pip install -e ".[dev]"

test: env
	$(BIN)/python -m pytest

test-live: env
	@echo "需要 TINIFY_API_KEY, 会消耗你的压缩额度"
	TINIFY_API_KEY=$${TINIFY_API_KEY:?请先设置 TINIFY_API_KEY} $(BIN)/python -m pytest -m network

build: env
	rm -rf dist build
	$(BIN)/python -m build

publish: build
	$(BIN)/python -m twine upload dist/*

clean:
	rm -rf dist build .pytest_cache *.egg-info
	find . -name '__pycache__' -type d -prune -exec rm -rf {} +
