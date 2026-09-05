from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, or_, Select
from sqlalchemy.ext.asyncio import AsyncSession


async def cursor_paginate(
    session: AsyncSession,
    stmt: Select,
    order_by: list[tuple],
    limit: int = 50,
    cursor: str | None = None,
    scalars: bool = True,
) -> dict:
    """
    Универсальная курсорная пагинация.
    
    order_by: список пар (колонка, направление). 
              Последняя колонка — обязательно уникальная (id).
    cursor:   "val1__val2__val3" (значения order_by последнего элемента)
    """
    if not order_by:
        raise ValueError("order_by required")

    clauses = [
        col.asc() if direction == "asc" else col.desc()
        for col, direction in order_by
    ]
    stmt = stmt.order_by(*clauses)

    if cursor:
        parts = cursor.split("__")
        if len(parts) != len(order_by):
            raise ValueError(f"Cursor has {len(parts)} parts, expected {len(order_by)}")

        values = []
        for (col, _), part in zip(order_by, parts):
            t = getattr(col, "type", None)
            tn = str(type(t))

            if "UUID" in tn:
                values.append(UUID(part))
            elif "DateTime" in tn:
                values.append(datetime.fromisoformat(part))
            elif "Integer" in tn:
                values.append(int(part))
            else:
                values.append(part)

        conditions = []
        for i in range(len(order_by)):
            col, direction = order_by[i]
            val = values[i]
            is_desc = direction == "desc"

            eq_conds = [order_by[j][0] == values[j] for j in range(i)]
            cmp = col < val if is_desc else col > val

            conditions.append(and_(*eq_conds, cmp) if eq_conds else cmp)

        stmt = stmt.where(or_(*conditions))

    stmt = stmt.limit(limit + 1)
    result = await session.execute(stmt)
    items = result.scalars().all() if scalars else result.all()

    has_more = len(items) > limit
    items = items[:limit]

    next_cursor = None
    if items and has_more:
        last = items[-1]
        vals = []
        for col, _ in order_by:
            val = getattr(last, col.key)
            vals.append(val.isoformat() if isinstance(val, datetime) else str(val))
        next_cursor = "__".join(vals)

    return {"items": items, "next_cursor": next_cursor, "has_more": has_more}