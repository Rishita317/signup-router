# AGENTS

## The task

`README.md` has the task: Part 1 is one request (a reply plus `out/routing.csv`) and `NOTES.md`; Part 2 is
`PRODUCTION.md`. The router is `router/handler.py` (the reply) and `router/route.py` (the routing table).
`CATALOG.md` describes the tables.

## Run

```bash
python3 start.py
```

The first run creates `.venv` and installs DuckDB. The page is at http://127.0.0.1:8765 (or the next free
port it prints).

## Try a message without the browser

```bash
python3 start.py ask "Which tables can you see?"
```

## Write the routing table

```bash
python3 start.py route
```

## Query the tables

```bash
python3 start.py sql "select * from product_signups limit 5"
```

## Build the submission zip

```bash
python3 start.py pack
```
