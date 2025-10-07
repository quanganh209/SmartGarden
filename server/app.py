from flask import Flask, request, jsonify, render_template
from flask_mysqldb import MySQL
from datetime import datetime, timezone, timedelta
import os, json, traceback
import MySQLdb 

# ==== AUTO-BOOTSTRAP MYSQL/MARIADB (ADD-ONLY) ====
def bootstrap_mysql_database():
    """
    Tạo database và bảng nếu chưa tồn tại.
    Dùng MySQL/MariaDB native (mysqlclient) – không phụ thuộc Flask.
    """
    host = app.config.get("MYSQL_HOST", "localhost")
    user = app.config.get("MYSQL_USER", "root")
    passwd = app.config.get("MYSQL_PASSWORD", "")
    dbname = app.config.get("MYSQL_DB", "smartgarden")

    # 1) Kết nối tới server (chưa chọn DB) để CREATE DATABASE IF NOT EXISTS
    conn = MySQLdb.connect(host=host, user=user, passwd=passwd, charset="utf8mb4")
    conn.autocommit(True)
    cur = conn.cursor()
    cur.execute(f"CREATE DATABASE IF NOT EXISTS `{dbname}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;")
    cur.close()
    conn.close()

    # 2) Kết nối vào DB vừa (hoặc sẵn) có để tạo bảng
    conn = MySQLdb.connect(host=host, user=user, passwd=passwd, db=dbname, charset="utf8mb4")
    conn.autocommit(True)
    cur = conn.cursor()

    # Bảng dữ liệu cảm biến – tương thích với code insert có sẵn
    cur.execute("""
        CREATE TABLE IF NOT EXISTS `sensor_logs` (
            `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
            `timestamp` DATETIME NOT NULL,
            `temperature` FLOAT NULL,
            `humidity` FLOAT NULL,
            `soil_moisture` FLOAT NULL,
            `light_state` TINYINT(1) NULL,
            `pump_on` TINYINT(1) NULL,
            PRIMARY KEY (`id`),
            INDEX `idx_timestamp` (`timestamp`)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """)

    # (Tuỳ chọn) chốt timezone session cho connection này (không bắt buộc)
    # cur.execute("SET time_zone = '+07:00';")

    cur.close()
    conn.close()

# GỌI KHỞI TẠO NGAY KHI APP KHỞI ĐỘNG (ADD-ONLY)
bootstrap_mysql_database()


app = Flask(__name__)

app.config.update(
    MYSQL_HOST='localhost',
    MYSQL_USER='root',
    MYSQL_PASSWORD='',
    MYSQL_DB='smartgarden',
    MYSQL_CURSORCLASS='DictCursor'
)
mysql = MySQL(app)

VN_TZ = timezone(timedelta(hours=7)) 

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FAILED_LOG = os.path.join(BASE_DIR, "failed_ingest.log")

LAST_DB_ERROR = None         
PENDING_BUFFER = 0          
LAST_INSERT_OK_AT = None      

@app.after_request
def add_header(resp):
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    return resp

def iso_to_mysql_dt(s: str) -> str:
    """
    ISO-8601 ('2025-10-06T18:08:00+07:00' hoặc '...Z')
    -> 'YYYY-MM-DD HH:MM:SS' THEO GMT+7 để lưu MySQL.
    """
    if not s:
        return datetime.now(VN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    try:
        s2 = s.replace("Z", "+00:00")       
        dt = datetime.fromisoformat(s2)     
        dt_vn = dt.astimezone(VN_TZ)       
        return dt_vn.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return datetime.now(VN_TZ).strftime("%Y-%m-%d %H:%M:%S")

def _append_failed(obj: dict):
    """Ghi 1 dòng JSON vào file đệm nếu DB lỗi."""
    global PENDING_BUFFER
    with open(FAILED_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    PENDING_BUFFER += 1

def _count_failed_file():
    """Đếm nhanh số dòng trong file đệm (khởi động)."""
    if not os.path.exists(FAILED_LOG):
        return 0
    count = 0
    with open(FAILED_LOG, "r", encoding="utf-8") as f:
        for _ in f:
            count += 1
    return count

def _try_insert_row(cur, rec):
    """Thực hiện INSERT 1 record đã chuẩn hóa. Ném lỗi cho caller xử lý."""
    cur.execute("""
        INSERT INTO sensor_logs(timestamp, temperature, humidity, soil_moisture, light_state, pump_on)
        VALUES (%s, %s, %s, %s, %s, %s)
    """, (
        rec["timestamp"], rec["temperature"], rec["humidity"],
        rec["soil_moisture"], rec["light_state"], rec["pump_on"]
    ))

def _drain_failed(max_batch=200):
    """
    Cố gắng ghi lại các record trong file đệm.
    Ghi thành công thì bỏ, thất bại thì giữ lại.
    """
    global PENDING_BUFFER, LAST_DB_ERROR, LAST_INSERT_OK_AT
    if not os.path.exists(FAILED_LOG):
        PENDING_BUFFER = 0
        return {"replayed": 0, "remaining": 0}

    with open(FAILED_LOG, "r", encoding="utf-8") as f:
        lines = f.readlines()

    if not lines:
        PENDING_BUFFER = 0
        return {"replayed": 0, "remaining": 0}

    to_process = lines[:max_batch]
    remain = lines[max_batch:]

    replayed = 0
    still_failed = []

    cur = mysql.connection.cursor()
    for ln in to_process:
        try:
            raw = json.loads(ln.strip())
            rec = {
                "timestamp": iso_to_mysql_dt(raw.get("timestamp")),
                "temperature": raw.get("temperature"),
                "humidity": raw.get("humidity"),
                "soil_moisture": raw.get("soil_moisture"),
                "light_state": 1 if str(raw.get("light_state")) == "1" else 0,
                "pump_on": 1 if str(raw.get("pump_on")) == "1" else 0,
            }
            _try_insert_row(cur, rec)
            replayed += 1
        except Exception as e:
            still_failed.append(ln)
            LAST_DB_ERROR = f"[REPLAY] {type(e).__name__}: {e}"

    if replayed > 0:
        mysql.connection.commit()
        LAST_INSERT_OK_AT = datetime.now(VN_TZ).isoformat()

    remain_lines = still_failed + remain
    with open(FAILED_LOG, "w", encoding="utf-8") as f:
        f.writelines(remain_lines)

    PENDING_BUFFER = len(remain_lines)
    return {"replayed": replayed, "remaining": PENDING_BUFFER}

PENDING_BUFFER = _count_failed_file()

# ==== WEB ====
@app.route("/")
def home():
    return render_template("index.html")

@app.route("/api/status")
def status():
    db_ok = True
    try:
        cur = mysql.connection.cursor()
        cur.execute("SELECT 1")
        cur.fetchone()
    except Exception as e:
        db_ok = False

    return jsonify({
        "db_ok": db_ok,
        "pending_buffer": PENDING_BUFFER,
        "last_db_error": LAST_DB_ERROR,
        "last_insert_ok_at": LAST_INSERT_OK_AT
    })

@app.route("/api/replay_failed", methods=["POST"])
def replay_failed():
    try:
        result = _drain_failed(max_batch=500)
        return jsonify({"ok": True, **result})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/ingest", methods=["POST"])
def ingest():
    global LAST_DB_ERROR, LAST_INSERT_OK_AT
    try:
        data = request.get_json(force=True)
        app.logger.info(f"[INGEST] raw: {data}")

        ts_mysql = iso_to_mysql_dt(data.get("timestamp"))

        def norm(v, lo=None, hi=None):
            try:
                if v is None or v == "": return None
                x = float(v)
                if (lo is not None and x < lo) or (hi is not None and x > hi): return None
                return x
            except Exception:
                return None

        rec = {
            "timestamp": ts_mysql,
            "temperature": norm(data.get("temperature"), -20, 80),
            "humidity": norm(data.get("humidity"), 0, 100),
            "soil_moisture": norm(data.get("soil_moisture"), 0, 100),
            "light_state": 1 if str(data.get("light_state")) == "1" else 0,
            "pump_on": 1 if str(data.get("pump_on")) == "1" else 0
        }

        cur = mysql.connection.cursor()
        _try_insert_row(cur, rec)
        mysql.connection.commit()
        LAST_DB_ERROR = None
        LAST_INSERT_OK_AT = datetime.now(VN_TZ).isoformat()

        _drain_failed(max_batch=200)

        app.logger.info(f"[INGEST] OK @ {rec['timestamp']} t={rec['temperature']} h={rec['humidity']} s={rec['soil_moisture']} L={rec['light_state']} P={rec['pump_on']}")
        return jsonify(success=True)

    except Exception as e:
        LAST_DB_ERROR = f"[INGEST] {type(e).__name__}: {e}"
        app.logger.exception("[INGEST] ERROR -> buffer to file")
        try:
            _append_failed(request.get_json(force=True))
        except Exception:
            pass
        return jsonify(success=False, buffered=True, error=str(e)), 202

@app.route("/api/current")
def current():
    cur = mysql.connection.cursor()
    cur.execute("""
        SELECT *,
               TIMESTAMPDIFF(
                 SECOND,
                 timestamp,
                 CONVERT_TZ(UTC_TIMESTAMP(), '+00:00', '+07:00')
               ) AS age_seconds
        FROM sensor_logs
        ORDER BY timestamp DESC
        LIMIT 1
    """)
    row = cur.fetchone()
    return jsonify(row or {})

@app.route("/api/history")
def history():
    from_t_raw = request.args.get("from")
    to_t_raw   = request.args.get("to")
    bucket     = request.args.get("bucket", "hour")

    now_vn = datetime.now(VN_TZ)
    if not to_t_raw:
        to_t_raw = now_vn.isoformat()
    if not from_t_raw:
        from_t_raw = (now_vn - timedelta(days=1)).isoformat()

    from_t = iso_to_mysql_dt(from_t_raw)
    to_t   = iso_to_mysql_dt(to_t_raw)

    fmt_map = {
        "day":    "%Y-%m-%d",
        "hour":   "%Y-%m-%d %H:00:00",
        "minute": "%Y-%m-%d %H:%i:00",
        "second": "%Y-%m-%d %H:%i:%s",
    }
    group_fmt = fmt_map.get(bucket, "%Y-%m-%d %H:00:00")

    cur = mysql.connection.cursor()
    cur.execute("""
        SELECT DATE_FORMAT(timestamp, %s) AS bucket_start,
               AVG(temperature)   AS avg_temp,
               AVG(humidity)      AS avg_hum,
               AVG(soil_moisture) AS avg_soil
        FROM sensor_logs
        WHERE timestamp BETWEEN %s AND %s
        GROUP BY bucket_start
        ORDER BY bucket_start
    """, (group_fmt, from_t, to_t))
    rows = cur.fetchall()
    return jsonify(rows)

@app.route("/favicon.ico")
def favicon():
    return ("", 204)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
