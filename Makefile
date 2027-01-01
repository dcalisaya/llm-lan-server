.PHONY: setup setup-local lab recommend start server server-bg splash-bg mirai-bg ollama-bg models console status logs stop stop-api down api api-bg up test bench clean help smoke smoke-degraded

HELP_FMT = \033[36m%-20s\033[0m %s\n

help: ## Show this help
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z_-]+:.*##/ {printf "$(HELP_FMT)", $$1, $$2}' $(MAKEFILE_LIST)

setup: ## Install dependencies and resolve llama.cpp
	@bash scripts/setup.sh

setup-local: ## Prepare the proxy and model registry without building llama.cpp
	@bash scripts/setup.sh --proxy-only

lab: ## Serve the local hardware and runtime diagnostics panel
	@if [ ! -x .venv/bin/python ]; then printf '%s\n' 'Ejecuta make setup-local para preparar LLM LAN Server.'; exit 1; fi
	@if [ -x bin/llm-lan ] || [ -x recommender/target/release/llm-lan-server-recommend ]; then :; elif command -v cargo >/dev/null 2>&1; then cargo build --release --manifest-path recommender/Cargo.toml; else printf '%s\n' 'Rust/cargo no está instalado; el Lab abrirá sin recomendaciones. Instala Rust para habilitarlas.'; fi
	@.venv/bin/python -m src.lab.panel

recommend: ## Recommend a model and runtime for this machine
	@if [ -x bin/llm-lan ]; then exec bin/llm-lan recommend $(ARGS); \
	elif [ -x recommender/target/release/llm-lan-server-recommend ]; then exec recommender/target/release/llm-lan-server-recommend $(ARGS); \
	else cargo run --release --quiet --manifest-path recommender/Cargo.toml -- $(ARGS); fi

start: ## Start a local model with guided defaults
	@if [ ! -x .venv/bin/python ]; then printf '%s\n' 'Ejecuta make setup-local para preparar LLM LAN Server.'; exit 1; fi
	@.venv/bin/python scripts/console.py start

server: ## Start llama.cpp server with active model
	@MODEL_NAME="$(MODEL)" CONTEXT_PROFILE="$(CONTEXT_PROFILE)" bash scripts/start-server.sh

server-bg: ## Start llama.cpp in background
	@MODEL_NAME="$(MODEL)" CONTEXT_PROFILE="$(CONTEXT_PROFILE)" bash scripts/start-server-bg.sh

splash-bg: ## Start Splash as the inference backend behind the LLM LAN Server API
	@SPLASH_MODEL="$(SPLASH_MODEL)" SPLASH_SERVED_MODEL_NAMES="$(SPLASH_SERVED_MODEL_NAMES)" SPLASH_CONTEXT_SIZE="$(SPLASH_CONTEXT_SIZE)" SPLASH_CONTEXT_PROFILE="$(SPLASH_CONTEXT_PROFILE)" SPLASH_EXPERT_MEMORY="$(SPLASH_EXPERT_MEMORY)" SPLASH_LANGUAGE_ONLY="$(SPLASH_LANGUAGE_ONLY)" SPLASH_MAX_MEMORY="$(SPLASH_MAX_MEMORY)" SPLASH_MAX_CONCURRENT_REQUESTS="$(SPLASH_MAX_CONCURRENT_REQUESTS)" SPLASH_KV_FORMAT="$(SPLASH_KV_FORMAT)" bash scripts/start-splash-bg.sh

mirai-bg: ## Start mirai (uzu) as the inference backend behind the LLM LAN Server API
	@MIRAI_MODEL="$(MIRAI_MODEL)" MIRAI_SERVED_MODEL_NAME="$(MIRAI_SERVED_MODEL_NAME)" MIRAI_CONTEXT_PROFILE="$(MIRAI_CONTEXT_PROFILE)" bash scripts/start-mirai-bg.sh

ollama-bg: ## Start Ollama as the inference backend behind the LLM LAN Server API (console route; never downloads weights)
	@MODEL_NAME="$(MODEL)" LLAMA_PORT="$(LLAMA_PORT)" bash scripts/start-ollama-bg.sh

models: ## List configured models and local availability
	@if [ -x .venv/bin/python ]; then .venv/bin/python scripts/list-models.py; else python3 scripts/list-models.py; fi

.PHONY: console-classic console-build
console-build: ## Build the Rust console and recommender explicitly
	@set -eu; build=$$(mktemp -d); trap 'rm -rf "$$build"' EXIT; \
	cargo build --locked --release --manifest-path console/Cargo.toml --target-dir "$$build"; \
	mkdir -p bin; install -m 755 "$$build/release/llm-lan" bin/llm-lan.new; \
	mv -f bin/llm-lan.new bin/llm-lan

console: ## Open Ratatui when available, otherwise use the classic console
	@if [ -t 0 ] && [ -t 1 ] && [ "$$TERM" != dumb ] && [ -x bin/llm-lan ]; then \
		exec bin/llm-lan; \
	else $(MAKE) -s console-classic; fi

console-classic: ## Open the text menu without terminal control sequences
	@if [ -x .venv/bin/python ]; then .venv/bin/python scripts/console.py; else python3 scripts/console.py; fi

status: ## Show services, model, ports and client configuration
	@if [ -x .venv/bin/python ]; then .venv/bin/python scripts/status.py; else python3 scripts/status.py; fi

logs: ## Show recent backend and API logs
	@tail -n 60 logs/server.log logs/api.log 2>/dev/null || true

stop: ## Stop the active inference backend
	@bash scripts/stop-server.sh

stop-api: ## Stop the background API
	@bash scripts/stop-api.sh

down: ## Stop API and the active inference backend
	@bash scripts/stop-services.sh

api: ## Start the OpenAI-compatible proxy
	@bash scripts/run-api.sh

api-bg: ## Start the OpenAI-compatible proxy in background
	@bash scripts/start-api.sh

up: server-bg api-bg ## Start backend and API in background

test: ## Run local unit and contract tests
	@if [ -x .venv/bin/python ]; then .venv/bin/python -m pytest tests/ -v; else python3 -m pytest tests/ -v; fi

smoke: ## Run E2E smoke tests (services health, /v1/models, chat JSON+SSE)
	@if [ -x .venv/bin/python ]; then .venv/bin/python scripts/smoke.py; else python3 scripts/smoke.py; fi

smoke-degraded: ## Smoke test that stops the backend and verifies degraded handling
	@if [ -x .venv/bin/python ]; then .venv/bin/python scripts/smoke.py --degraded; else python3 scripts/smoke.py --degraded; fi

bench: ## Run benchmark suite
	@if [ -x .venv/bin/python ]; then .venv/bin/python -m workflows.benchmark.runner; else python3 -m workflows.benchmark.runner; fi

clean: ## Remove logs and caches
	rm -rf logs/*.log logs/*.jsonl __pycache__ .pytest_cache
	@find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true

.PHONY: engine-check
engine-check: ## Compare llama.cpp with upstream releases (online, read-only)
	@.venv/bin/python -m src.server.engine_updates
