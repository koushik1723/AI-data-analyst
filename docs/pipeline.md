# Analyst pipeline (LangGraph)

Generated from `backend/app/graph.py` (`build_graph().get_graph().draw_mermaid()`).

The `analyzer` node handles "why" questions: it runs a fixed set of drill-down queries
(drivers, regions, categories) instead of asking the LLM for SQL, and falls back to
`sql_writer` if it can't investigate.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	input_guard(input_guard)
	blocked(blocked)
	planner(planner)
	analyzer(analyzer)
	sql_writer(sql_writer)
	validator(validator)
	insight(insight)
	output_guard(output_guard)
	unanswerable(unanswerable)
	failed(failed)
	__end__([<p>__end__</p>]):::last
	__start__ --> input_guard;
	analyzer -.-> insight;
	analyzer -.-> sql_writer;
	input_guard -.-> blocked;
	input_guard -.-> planner;
	insight --> output_guard;
	output_guard -.-> __end__;
	output_guard -.-> insight;
	planner -.-> analyzer;
	planner -.-> sql_writer;
	planner -.-> unanswerable;
	sql_writer --> validator;
	validator -.-> failed;
	validator -.-> insight;
	validator -.-> sql_writer;
	blocked --> __end__;
	failed --> __end__;
	unanswerable --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```
