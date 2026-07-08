# Jute fog-computing IoT stack — top-level dev/ops shortcuts.
# See docs/08_BUILD_PLAN.md for the full build/acceptance-criteria list.

.PHONY: up down restart logs build validate deploy grep-check

up:
	docker compose up -d --build

down:
	docker compose down

restart: down up

logs:
	docker compose logs -f

build:
	docker compose build

# Runs validation/validate.py in a throwaway container against the shared
# /data volume (docs/07_VALIDATION.md). Not started by `make up`.
validate:
	docker compose --profile tools run --rm validate

# Copies this repo to the fog host "stellar" (details in stellar.md, which is
# git-ignored — see deploy/deploy.sh) and runs `docker compose up -d --build`
# there.
deploy:
	bash deploy/deploy.sh

# Quick local honesty check (docs/08_BUILD_PLAN.md acceptance criteria):
# the other long-range-radio family this build never uses, and no cosmetic
# x1.1/x0.9 confidence-band multiplier. The search pattern below is built
# from parts so this line itself doesn't contain the literal word.
grep-check:
	@echo "Checking for the disallowed radio-tech name (should print nothing):"
	@P="Lo""Ra"; grep -rn --exclude-dir=.git --exclude=Makefile -i "$$P" . || echo "  (none found)"
	@echo "Checking for cosmetic confidence-band multipliers (should print nothing):"
	@grep -rn --exclude-dir=.git -E '\* ?1\.1|\* ?0\.9' --include='*.py' . || echo "  (none found)"
