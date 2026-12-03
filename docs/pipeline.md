# Analyst pipeline (LangGraph)

Generated from `backend/app/graph.py` (`build_graph().get_graph().draw_mermaid()`).

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	planner(planner)
	sql_writer(sql_writer)
	validator(validator)
	insight(insight)
	unanswerable(unanswerable)
	failed(failed)
	__end__([<p>__end__</p>]):::last
	__start__ --> planner;
	planner -.-> sql_writer;
	planner -.-> unanswerable;
	sql_writer --> validator;
	validator -.-> failed;
	validator -.-> insight;
	validator -.-> sql_writer;
	failed --> __end__;
	insight --> __end__;
	unanswerable --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```
