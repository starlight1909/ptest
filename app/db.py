
import os, mysql.connector
from mysql.connector import Error
from dotenv import load_dotenv

load_dotenv()
DB_CONFIG = {
    "host": os.getenv("MYSQL_HOST","127.0.0.1"),
    "port": int(os.getenv("MYSQL_PORT","3306")),
    "database": os.getenv("MYSQL_DB","weather"),
    "user": os.getenv("MYSQL_USER","weather_writer"),
    "password": os.getenv("MYSQL_PASSWORD",""),
    "autocommit": True,
}

def get_conn():
    return mysql.connector.connect(**DB_CONFIG)
