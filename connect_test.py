
import os
import mysql.connector
from mysql.connector import Error

# 1) Load environment variables from .env
try:
    from dotenv import load_dotenv
    load_dotenv()  # looks for .env in current directory
except Exception:
    pass  # still works if you prefer OS-level environment variables

# 2) Read env vars
DB_CONFIG = {
    "host": os.getenv("MYSQL_HOST", "127.0.0.1"),
    "port": int(os.getenv("MYSQL_PORT", "3306")),
    "database": os.getenv("MYSQL_DB", "weather"),
    "user": os.getenv("MYSQL_USER", "root"),
    "password": os.getenv("MYSQL_PASSWORD", ""),
    "autocommit": True,
}

TABLE_NAME = "air_temperature_s109"

DDL = f"""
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

INSERT_SAMPLE_SQL = f"""
INSERT INTO `{TABLE_NAME}` (station_id, station_name, timestamp_utc, temperature_c, reading_unit)
VALUES (%s, %s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
    station_name = VALUES(station_name),
    temperature_c = VALUES(temperature_c),
    reading_unit  = VALUES(reading_unit);
"""

def connect_and_test():
    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        print("✅ Connected to MySQL.")
        with conn.cursor() as cur:
            # create table if not exists
            cur.execute(DDL)
            # insert a tiny test row (replace with real data later)
            cur.execute(
                INSERT_SAMPLE_SQL,
                ("S109", "Ang Mo Kio Avenue 5", "2026-01-16 05:00:00", 29.5, "deg C"),
            )
        print(f"✅ Table `{TABLE_NAME}` ready and test row inserted (or updated).")
    except Error as e:
        print("❌ MySQL error:", e)
    finally:
        try:
            conn.close()
        except Exception:
            pass

if __name__ == "__main__":
    connect_and_test()
