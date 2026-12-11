.PHONY: test

PYTHON ?= python3

test:
	PYTHONPATH=.:tests $(PYTHON) -m unittest discover -s tests -v
