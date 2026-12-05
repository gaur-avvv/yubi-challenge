PYTHON ?= python

.PHONY: run test full verify judge bench eval tier2 serve env docker-judge docker-api

# The default path is deliberately stdlib-only and performs no network access.
run: test
	$(PYTHON) tools/benchmark.py

test:
	$(PYTHON) -m unittest discover -s tests -v

full: test verify

verify:
	$(PYTHON) -c "import sys; sys.path.insert(0, 'src'); from pathlib import Path; from yuguard.policy_compiler import load_policy; p=load_policy(Path('config/policy.toml')); print('POLICY_OK', len(p.rules), p.policy_hash)"

# One-command judge verification: policy + tests + benchmark + Tier-2 eval +
# a scripted end-to-end call.  Exits 0 only when every check passes.
judge:
	$(PYTHON) tools/judge_check.py

bench:
	$(PYTHON) tools/benchmark.py

eval:
	$(PYTHON) tools/eval_tier2.py

tier2:
	$(PYTHON) tools/train_tier2.py

# Frontend console regression tests (Node.js 18+, no npm install required).
frontend-test:
	node --test tests/frontend_console.test.cjs

# Generate a .env with random secrets for the Docker demo.
env:
	$(PYTHON) tools/setup_env.py

# Start the API and the browser console on http://127.0.0.1:8000/
serve:
	PYTHONPATH=src $(PYTHON) -m yuguard.cli serve

docker-judge:
	docker build -t yuguard .
	docker run --rm yuguard

docker-api:
	$(PYTHON) tools/setup_env.py
	docker compose up --build
