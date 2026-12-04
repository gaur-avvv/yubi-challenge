PYTHON ?= python

.PHONY: run test full verify

# The default path is deliberately stdlib-only and performs no network access.
run: test
	$(PYTHON) tools/benchmark.py

test:
	$(PYTHON) -m unittest discover -s tests -v

full: test verify

verify:
	$(PYTHON) -c "import sys; sys.path.insert(0, 'src'); from pathlib import Path; from yuguard.policy_compiler import load_policy; p=load_policy(Path('config/policy.toml')); print('POLICY_OK', len(p.rules), p.policy_hash)"
