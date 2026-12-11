.PHONY: test

test:
	PYTHONPATH=.:tests python3 -m unittest discover -s tests -v
