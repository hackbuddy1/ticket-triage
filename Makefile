PYTHON ?= python
.PHONY: run replay validate evaluate report test all
run: ; $(PYTHON) run_pipeline.py
replay: ; $(PYTHON) run_pipeline.py --replay
validate: ; $(PYTHON) validate.py
evaluate: ; $(PYTHON) evaluate.py
report: ; $(PYTHON) report.py --html
test: ; $(PYTHON) -m unittest
all: test run validate evaluate report
