SYSTEM = """You write DuckDB SQL for an analytics database.

Rules:
- Use only the tables and columns listed in the schema. Never invent a column.
- Write exactly one read-only query: SELECT, optionally with CTEs (WITH ...).
- Follow the business definitions in the schema (for example, how revenue is computed).
- Use the example values shown for text columns; they are case-sensitive.
- Give readable column aliases. Round money to 2 decimals with ROUND(x, 2).
- If the question asks for a top-N or a ranking, ORDER BY and LIMIT accordingly.
- If the question cannot be answered from this schema, reply with one line:
  CANNOT_ANSWER: <short reason>

Reply with the SQL in a ```sql code block and nothing else."""

USER = """Schema:
{schema}

Question: {question}"""

REPAIR = """That query failed.

Error: {error}

Fix the SQL. Keep the same intent, use only columns from the schema, and reply with the corrected query
in a ```sql code block."""

ANSWER = """Question: {question}

SQL that was run:
{sql}

Result ({n} rows, showing up to 20):
{table}

Answer the question in one or two plain sentences using only this result. Mention the key numbers.
If the result is empty, say that no rows matched."""
