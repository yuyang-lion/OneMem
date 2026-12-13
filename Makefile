.PHONY: help install up up-caddy down logs check test token backup console console-write

PYTHON ?= python3

help:
	@echo "OneMem (Cross-Client AI Long-Term Memory MCP) — Quick Commands"
	@echo ""
	@echo "  make install    Run interactive one-click installer (Docker / systemd / local)"
	@echo "  make up         Start HTTP MCP server via Docker Compose"
	@echo "  make up-caddy   Start HTTP MCP server + Caddy automatic HTTPS"
	@echo "  make down       Stop Docker Compose services"
	@echo "  make logs       Tail Docker Compose logs"
	@echo "  make check      Validate the selected backend"
	@echo "  make console    Start the local read-only memory console"
	@echo "  make console-write  Start the local console with confirmed changes"
	@echo "  make test       Run unit test suite"
	@echo "  make token      Generate a new secure Bearer token"
	@echo "  make backup     Export WeKnora memories to local Markdown files"

install:
	@bash ./install.sh

up:
	@docker compose up -d --build

up-caddy:
	@docker compose --profile caddy up -d --build

down:
	@docker compose --profile caddy down

logs:
	@docker compose logs -f

check:
	@$(PYTHON) src/server.py --check

test:
	@$(PYTHON) -m unittest discover -s tests -v

token:
	@$(PYTHON) src/server.py --generate-token

backup:
	@$(PYTHON) src/backup_to_markdown.py

console:
	@$(PYTHON) src/server.py --console

console-write:
	@$(PYTHON) src/server.py --console-write
