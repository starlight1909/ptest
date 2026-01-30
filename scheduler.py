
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
API_URL_TEMP = "https://api-open.data.gov.sg/v2/real-time/api/air-temperature"
API_URL_RH   = "https://api-open.data.gov.sg/v2/real-time/api/relative-humidity"
TARGET_DEVICE_ID = "S109"  # Ang Mo Kio Avenue 5
API_KEY = os.getenv("DATA_GOV_SG_API_KEY")  # optional, but recommended in production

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
    """
    Create the table if missing; ensure humidity columns exist.
    The table keeps a unique key on (station_id, timestamp_utc) so temp and humidity
    for the same timestamp end up in one row.
    """
    ddl_create = f"""
    CREATE TABLE IF NOT EXISTS `{TABLE_NAME}` (
        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
        station_id VARCHAR(16) NOT NULL,
        station_name VARCHAR(128) NULL,
        timestamp_utc DATETIME NOT NULL,
        temperature_c DECIMAL(5,2) NULL,
        reading_unit VARCHAR(32) NULL,
        -- new fields for humidity:
        humidity_pct DECIMAL(5,2) NULL,
        humidity_unit VARCHAR(32) NULL,
        ingested_at_utc TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (id),
        UNIQUE KEY uniq_station_ts (station_id, timestamp_utc)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """
    ddl_add_humidity = f"""
    ALTER TABLE `{TABLE_NAME}`
        ADD COLUMN IF NOT EXISTS humidity_pct DECIMAL(5,2) NULL,
        ADD COLUMN IF NOT EXISTS humidity_unit VARCHAR(32) NULL;
    """
    with conn.cursor() as cur:
        cur.execute(ddl_create)
        try:
            cur.execute(ddl_add_humidity)
        except Error:
            # For older MySQL versions without IF NOT EXISTS on columns,
            # attempt adding each column separately.
            try:
                cur.execute(f"ALTER TABLE `{TABLE_NAME}` ADD COLUMN humidity_pct DECIMAL(5,2) NULL;")
            except Error:
                pass
            try:
                cur.execute(f"ALTER TABLE `{TABLE_NAME}` ADD COLUMN humidity_unit VARCHAR(32) NULL;")
            except Error:
                pass


def parse_iso_to_utc(ts: str) -> datetime:
    """
    Parse ISO 8601 timestamp that may end with 'Z' or an offset like '+08:00',
    and convert to UTC.
    """
    try:
        if ts.endswith("Z"):
            ts = ts.replace("Z", "+00:00")
        dt = datetime.fromisoformat(ts)
        return dt.astimezone(timezone.utc)
    except Exception as e:
        logger.warning("Failed to parse timestamp '%s': %s; storing as now(UTC)", ts, e)
        return datetime.now(tz=timezone.utc)


def _fetch_latest_from_endpoint(api_url: str) -> Optional[Dict]:
    """
    Generic fetcher for the v2 real-time weather endpoints.
    Returns a dict with ('station_name', 'timestamp_utc', 'value', 'unit') for S109 or None if missing.
    """
    headers = {}
    if API_KEY:
        headers["x-api-key"] = API_KEY  # optional; improves rate limits in prod

    resp = requests.get(api_url, headers=headers, timeout=20)
    resp.raise_for_status()
    payload = resp.json()

    data = payload.get("data") or {}

    # station name lookup
    station_name = None
    for stn in data.get("stations", []):
        if stn.get("id") == TARGET_DEVICE_ID or stn.get("deviceId") == TARGET_DEVICE_ID:
            station_name = stn.get("name")
            break

    readings_blocks = data.get("readings", [])
    if not readings_blocks:
        return None

    for block in readings_blocks:
        ts_str = block.get("timestamp")
        for point in block.get("data", []):
            if point.get("stationId") == TARGET_DEVICE_ID:
                value = point.get("value")
                ts_utc = parse_iso_to_utc(ts_str) if ts_str else datetime.now(tz=timezone.utc)
                return {
                    "station_name": station_name or TARGET_DEVICE_ID,
                    "timestamp_utc": ts_utc.replace(tzinfo=None),  # store naive UTC in DATETIME
                    "value": float(value) if value is not None else None,
                    "unit": data.get("readingUnit"),
                }
    return None


def fetch_latest_temperature() -> Optional[Dict]:
    """
    Fetch latest temperature for S109.
    Returns: {"station_name", "timestamp_utc", "value", "unit"} where unit is usually "deg C".
    """
    return _fetch_latest_from_endpoint(API_URL_TEMP)


def fetch_latest_humidity() -> Optional[Dict]:
    """
    Fetch latest relative humidity for S109.
    Returns: {"station_name", "timestamp_utc", "value", "unit"} where unit is "percentage".
    """
    return _fetch_latest_from_endpoint(API_URL_RH)


def upsert_temperature(conn, rec: Dict):
    """
    Upsert temperature into the row keyed by (station_id, timestamp_utc).
    If the row exists, update temperature fields; else insert new row.
    """
    sql = f"""
        INSERT INTO `{TABLE_NAME}` (station_id, station_name, timestamp_utc, temperature_c, reading_unit)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            station_name = VALUES(station_name),
            temperature_c = VALUES(temperature_c),
            reading_unit  = VALUES(reading_unit);
    """
    args = ("S109", rec["station_name"], rec["timestamp_utc"], rec["value"], rec["unit"] or "deg C")
    with conn.cursor() as cur:
        cur.execute(sql, args)


def upsert_humidity(conn, rec: Dict):
    """
    Upsert humidity into the row keyed by (station_id, timestamp_utc).
    If the row exists, update humidity fields; else insert new row.
    """
    sql = f"""
        INSERT INTO `{TABLE_NAME}` (station_id, station_name, timestamp_utc, humidity_pct, humidity_unit)
        VALUES (%s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            station_name = VALUES(station_name),
            humidity_pct = VALUES(humidity_pct),
            humidity_unit= VALUES(humidity_unit);
    """
    args = ("S109", rec["station_name"], rec["timestamp_utc"], rec["value"], rec["unit"] or "percentage")
    with conn.cursor() as cur:
        cur.execute(sql, args)


def job():
    """Scheduler job: fetch latest temp & humidity and upsert into one table."""
    try:
        conn = get_db_connection()
        try:
            ensure_table(conn)

            # Temperature
            t = fetch_latest_temperature()
            if t:
                upsert_temperature(conn, t)
                logger.info("Saved TEMP S109 @ %s: %.2f %s",
                            t["timestamp_utc"].isoformat(sep=" "),
                            t["value"] if t["value"] is not None else float("nan"),
                            t["unit"] or "deg C")

            # Humidity
            h = fetch_latest_humidity()
            if h:
                upsert_humidity(conn, h)
                logger.info("Saved RH   S109 @ %s: %.2f %s",
                            h["timestamp_utc"].isoformat(sep=" "),
                            h["value"] if h["value"] is not None else float("nan"),
                            h["unit"] or "percentage")

        finally:
            conn.close()

    except requests.HTTPError as he:
        logger.warning("HTTP error from API: %s", he)
    except Exception as e:
        logger.error("Job failed: %s", e)


def main():
    # Run once at startup, then every 5 minutes aligned to wall-clock
    job()
    scheduler = BackgroundScheduler(timezone="Asia/Singapore")
    scheduler.add_job(job, CronTrigger.from_crontab("*/5 * * * *"), id="s109_poll")
    scheduler.start()
    logger.info("Scheduler started (every 5 minutes). Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(3600)
    except (KeyboardInterrupt, SystemExit):
        logger.info("Shutting down scheduler...")
        scheduler.shutdown()


if __name__ == "__main__":
    main()
