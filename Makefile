.PHONY: setup dev stop logs test lint

setup:
	test -f .env || cp .env.example .env
	./infrastructure/validate-citydb-platform.sh
	mkdir -p storage/uploads storage/exports storage/reports storage/tiles storage/tmp
	./infrastructure/verify-images.sh
	./infrastructure/build-3dcitydb.sh
	docker compose build api worker web
	docker compose up -d db redis
	docker compose up -d --wait --wait-timeout 300 db redis
	./infrastructure/run-migrations.sh
	docker compose up -d
	docker compose up -d --wait --wait-timeout 300
	@printf '%s\n' 'OwlCity UI: http://localhost:3000' 'OwlCity API health: http://localhost:8000/api/v1/health'

dev:
	./infrastructure/validate-citydb-platform.sh
	docker compose up --build -d
	docker compose ps

stop:
	./infrastructure/validate-citydb-platform.sh
	docker compose down

logs:
	./infrastructure/validate-citydb-platform.sh
	docker compose logs --tail=200 -f

test:
	./infrastructure/validate-citydb-platform.sh
	docker compose run --rm api pytest apps/api/tests tests/foundation
	docker compose run --rm worker pytest apps/worker/tests
	docker compose run --rm web pnpm test

lint:
	./infrastructure/validate-citydb-platform.sh
	docker compose run --rm api ruff check apps/api apps/worker tests
	docker compose run --rm web pnpm lint
	docker compose run --rm web pnpm typecheck
