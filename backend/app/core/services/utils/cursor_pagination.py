from datetime import datetime
from uuid import UUID
import base64
import json

from sqlalchemy import and_, or_, Select
from sqlalchemy.ext.asyncio import AsyncSession


class InvalidCursorError(ValueError):
    """A client supplied an invalid pagination cursor."""


def _decode_cursor(cursor: str, order_by: list[tuple]) -> list:
    try:
        if cursor.startswith("v1."):
            encoded = cursor[3:]
            payload = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
            parts = json.loads(payload)
        else:
            # Accept cursors issued by the previous delimiter-based implementation.
            parts = cursor.split("__")
        if not isinstance(parts, list) or len(parts) != len(order_by) or not all(isinstance(p, str) for p in parts):
            raise ValueError("Wrong cursor shape")
        values = []
        for (column, _), part in zip(order_by, parts):
            try:
                value_type = column.type.python_type
            except NotImplementedError:
                # SQLModel AutoString and datetime decorators expose their base type.
                value_type = column.type.impl.python_type
            if value_type is datetime:
                values.append(datetime.fromisoformat(part))
            elif value_type in (UUID, int, str):
                values.append(value_type(part))
            else:
                raise ValueError("Unsupported cursor type")
        return values
    except (ValueError, TypeError, UnicodeError) as exc:
        raise InvalidCursorError("Invalid pagination cursor") from exc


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
    cursor: непрозрачный токен со значениями order_by последнего элемента.
            Также принимаются ранее выданные токены "val1__val2__val3".
    """
    if not order_by:
        raise ValueError("order_by required")

    clauses = [
        col.asc() if direction == "asc" else col.desc()
        for col, direction in order_by
    ]
    stmt = stmt.order_by(None).order_by(*clauses)

    if cursor:
        values = _decode_cursor(cursor, order_by)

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
        payload = json.dumps(vals, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        next_cursor = "v1." + base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")

    return {"items": items, "next_cursor": next_cursor, "has_more": has_more}
