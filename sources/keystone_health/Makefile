.PHONY: lint test clean manifest verify ci

lint:
	flake8 .

test:
	pytest -q

clean:
	rm -rf .coverage .pytest_cache

manifest:
	python3 scripts/repo_verify.py manifest-write

verify:
	python3 scripts/repo_verify.py build-check
	python3 scripts/repo_verify.py manifest-check

ci: lint test clean
