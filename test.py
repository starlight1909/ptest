
import os
import time
import logging
from datetime import datetime, timezone
from typing import Optional, Dict

import requests
import mysql.connector
from mysql.connector import Error
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

try:
    # Load .env if present
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# --- Configuration ---
API_URL = "https://api-open.data.gov.sg/v2/real-time/api/air-temperature"
TARGET_DEVICE_ID = "S109"  # Ang Mo Kio Avenue 5
API_KEY = os.getenv("DATA_GOV_SG_API_KEY")  # optional

DB_CONFIG = {
    "host": os.getenv("MYSQL_HOST", "127.0.0.1"),
    "port": int(os.getenv("MYSQL_PORT", "3306")),
    "database": os.getenv("MYSQL_DB", "weather"),
    "user": os.getenv("MYSQL_USER", "root"),
    "password": os.getenv("MYSQL_PASSWORD", ""),
    "autocommit": True,
}

TABLE_NAME = "air_temperature_s109"

# --- Logging ---
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("s109_scheduler")


def get_db_connection():
    """Create and return a MySQL connection."""
    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        return conn
    except Error as e:
        logger.error("MySQL connection failed: %s", e)
        raise


def ensure_table(conn):
    """Create table if it doesn't exist. Enforces uniqueness per timestamp+station."""
    ddl = f"""
    CREATE TABLE IF NOT EXISTS `{TABLE_NAME}` (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        station_id VARCHAR(16) NOT NULL,
        station_name VARCHAR(128) NULL,
        timestamp_utc DATETIME NOT NULL,
        temperature_c DECIMAL(5,2) NULL,
        reading_unit VARCHAR(32) NULL,
        ingested_at_utc TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (id),
        UNIQUE KEY uniq_station_ts (station_id, timestamp_utc)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """
    with conn.cursor() as cur:
        cur.execute(ddl)


def parse_iso_to_utc(ts: str) -> datetime:
    """
    Parse ISO 8601 timestamp that may end with 'Z' or an offset like '+08:00',
    and convert to UTC.
    """
    try:
        # Python's fromisoformat supports offsets like '+08:00'
        # For 'Z', normalize to '+00:00' first
        if ts.endswith("Z"):
            ts = ts.replace("Z", "+00:00")
        dt = datetime.fromisoformat(ts)
        return dt.astimezone(timezone.utc)
    except Exception as e:
        logger.warning("Failed to parse timestamp '%s': %s; storing as now(UTC)", ts, e)
        return datetime.now(tz=timezone.utc)


def fetch_latest_s109() -> Optional[Dict]:
    """
    Call the real-time API (latest) and return a dict for S109:
    {
        "timestamp_utc": datetime,
        "temperature_c": float,
        "station_id": "S109",
        "station_name": "...",
        "reading_unit": "deg C"   # when present in payload
    }
    Returns None if not found.
    """
    headers = {}
    if API_KEY:
        headers["x-api-key"] = API_KEY  # optional, improves reliability in production

    resp = requests.get(API_URL, headers=headers, timeout=20)
    resp.raise_for_status()
    payload = resp.json()

    # Expected payload shape per dataset docs:
    # data: { stations: [...], readings: [{timestamp, data:[{stationId, value}, ...]}], readingUnit, ... }
    data = payload.get("data") or {}

    # Build station lookup for friendliness
    station_name = None
    for stn in data.get("stations", []):
        if stn.get("id") == TARGET_DEVICE_ID or stn.get("deviceId") == TARGET_DEVICE_ID:
            station_name = stn.get("name")
            break

    # Get the most recent readings block (usually single latest timestamp)
    readings_blocks = data.get("readings", [])
    if not readings_blocks:
        logger.info("No readings returned by API (code=%s, msg=%s)", payload.get("code"), payload.get("errorMsg"))
        return None

    # Typically the list already contains the latest first; just iterate
    for block in readings_blocks:
        ts_str = block.get("timestamp")
        for point in block.get("data", []):
            if point.get("stationId") == TARGET_DEVICE_ID:
                value = point.get("value")
                ts_utc = parse_iso_to_utc(ts_str) if ts_str else datetime.now(tz=timezone.utc)
                return {
                    "timestamp_utc": ts_utc.replace(tzinfo=None),  # store naive UTC in MySQL DATETIME
                    "temperature_c": float(value) if value is not None else None,
                    "station_id": TARGET_DEVICE_ID,
                    "station_name": station_name or TARGET_DEVICE_ID,
                    "reading_unit": data.get("readingUnit") or "deg C",
                }

    logger.info("No S109 entry in latest readings block.")
    return None


def upsert_record(conn, rec: Dict):
    """
    Insert the record; if (station_id, timestamp_utc) already exists, update the temperature.
    """
    sql = f"""
        INSERT INTO `{TABLE_NAME}` (station_id, station_name, timestamp_utc, temperature_c, reading_unit)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            station_name = VALUES(station_name),
            temperature_c = VALUES(temperature_c),
            reading_unit  = VALUES(reading_unit);
    """
    args = (
        rec["station_id"],
        rec["station_name"],
        rec["timestamp_utc"],
        rec["temperature_c"],
        rec["reading_unit"],
    )
    with conn.cursor() as cur:
        cur.execute(sql, args)


def job():
    """
    Scheduler job:
    - fetch latest S109 temperature
    - write to MySQL (upsert)
    """
    try:
        rec = fetch_latest_s109()
        if not rec:
            return
        conn = get_db_connection()
        try:
            ensure_table(conn)
            upsert_record(conn, rec)
            logger.info(
                "Saved %s at %s: %.2f °C",
                rec["station_id"],
                rec["timestamp_utc"].isoformat(sep=" "),
                rec["temperature_c"] if rec["temperature_c"] is not None else float("nan"),
            )
        finally:
            conn.close()
    except requests.HTTPError as he:
        # API may return 404 when data is temporarily not available, or 429 if rate-limited
        logger.warning("HTTP error from API: %s", he)
    except Exception as e:
        logger.error("Job failed: %s", e)


def main():
    # Kick once at startup so you get data immediately
    job()

    # Schedule every 5 minutes aligned to wall clock (*/5)
    scheduler = BackgroundScheduler(timezone="Asia/Singapore")
    scheduler.add_job(job, CronTrigger.from_crontab("*/5 * * * *"), id="s109_poll")
    scheduler.start()
    logger.info("Scheduler started (every 5 minutes). Press Ctrl+C to stop.")

    try:
        # Keep the main thread alive
        while True:
            time.sleep(3600)
    except (KeyboardInterrupt, SystemExit):
        logger.info("Shutting down scheduler...")
        scheduler.shutdown()


if __name__ == "__main__":
    main()
