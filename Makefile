PYTHON ?= python

.PHONY: run test full verify judge docker-judge bench eval tier2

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

docker-judge:
	docker build -t yuguard .
	docker run --rm yuguard
