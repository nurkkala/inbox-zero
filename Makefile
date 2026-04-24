.PHONY: plan fetch classify recommend execute execute-dry undo stats list top-senders trace diagrams clean clean-logs help

# Full planning pipeline: fetch → classify → recommend
plan: fetch classify recommend

# Individual steps
fetch:
	uv run fetch-inbox

fetch-full:
	uv run fetch-inbox --full

classify:
	uv run classify

classify-force:
	uv run classify --force

recommend:
	uv run recommend

execute-dry:
	uv run execute --dry-run

execute:
	uv run execute

undo:
	uv run undo

# Reports
list:
	uv run list-categories

top-senders:
	uv run top-senders

stats:
	uv run stats

clean: clean-logs

clean-logs:
	find logs -name "*.log" -delete
	@echo "Log files deleted."

diagrams:
	dot -Tsvg diagrams/pipeline.dot -o diagrams/pipeline.svg
	dot -Tpdf diagrams/pipeline.dot -o diagrams/pipeline.pdf

trace:
	uv run trace $(QUERY)

help:
	@echo "Targets:"
	@echo "  make plan          Fetch, classify, and generate recommendations"
	@echo "  make fetch         Fetch new messages (incremental)"
	@echo "  make fetch-full    Re-fetch all messages"
	@echo "  make classify      Classify new messages"
	@echo "  make classify-force Re-classify all messages"
	@echo "  make recommend     Generate action recommendations"
	@echo "  make execute-dry   Preview execute without modifying Gmail"
	@echo "  make execute       Archive, flag, and unsubscribe in Gmail"
	@echo "  make undo          Reverse last execute"
	@echo "  make list          Show category summary"
	@echo "  make top-senders   Show top senders"
	@echo "  make stats         Show inbox size trend"
	@echo "  make diagrams      Generate pipeline SVG and PDF (requires graphviz)"
	@echo "  make clean-logs    Delete *.log files from logs/ (keeps state, stats, undo)"
	@echo "  make clean         Same as clean-logs"
