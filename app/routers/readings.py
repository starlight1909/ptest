
from fastapi import APIRouter, Query, Response
from typing import Optional, List, Dict, Any
from datetime import datetime
import io, pandas as pd

from ..db import get_conn

router = APIRouter(prefix="/api", tags=["readings"])

STATION_ID = "S109"

@router.get("/latest")
def get_latest() -> Dict[str, Any]:
    """
    Return the latest row for S109. If temperature and humidity are recorded at
    slightly different instants, this picks the newest timestamp overall.
    """
    sql = """
        SELECT station_id, station_name, timestamp_utc, temperature_c, reading_unit,
               humidity_pct, humidity_unit
        FROM air_temperature_s109
        WHERE station_id=%s
        ORDER BY timestamp_utc DESC
        LIMIT 1
    """
    with get_conn() as conn, conn.cursor(dictionary=True) as cur:
        cur.execute(sql, (STATION_ID,))
        row = cur.fetchone()
    return {"data": row}

@router.get("/readings")
def get_readings(
    start: datetime = Query(..., description="UTC e.g. 2026-01-15T00:00:00"),
    end: datetime   = Query(..., description="UTC e.g. 2026-01-16T00:00:00"),
    limit: int = Query(10000, ge=1, le=100000)
) -> Dict[str, Any]:
    """
    Return rows for S109 within [start, end].
    """
    sql = """
        SELECT station_id, station_name, timestamp_utc, temperature_c, reading_unit,
               humidity_pct, humidity_unit
        FROM air_temperature_s109
        WHERE station_id=%s AND timestamp_utc BETWEEN %s AND %s
        ORDER BY timestamp_utc ASC
        LIMIT %s
    """
    with get_conn() as conn, conn.cursor(dictionary=True) as cur:
        cur.execute(sql, (STATION_ID, start, end, limit))
        rows = cur.fetchall()
    return {"count": len(rows), "data": rows}

@router.get("/export.xlsx")
def export_xlsx(
    start: datetime = Query(...),
    end: datetime   = Query(...),
):
    """
    Export readings within [start, end] to .xlsx
    """
    sql = """
        SELECT timestamp_utc, temperature_c AS temperature_degC, humidity_pct AS humidity_pct
        FROM air_temperature_s109
        WHERE station_id=%s AND timestamp_utc BETWEEN %s AND %s
        ORDER BY timestamp_utc ASC
    """
    with get_conn() as conn, conn.cursor(dictionary=True) as cur:
        cur.execute(sql, (STATION_ID, start, end))
        rows = cur.fetchall()

    df = pd.DataFrame(rows)
    output = io.BytesIO()
    # pandas writes XLSX via openpyxl/xlsxwriter; we'll rely on openpyxl. [7](https://pandas.pydata.org/pandas-docs/stable/reference/api/pandas.DataFrame.to_excel.html)
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="S109", index=False)
    output.seek(0)
    headers = {
        "Content-Disposition": f'attachment; filename="S109_{start.date()}_{end.date()}.xlsx"'
    }
    return Response(content=output.read(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers=headers)
