from flask import Flask, request, jsonify, render_template
from flask_mysqldb import MySQL
from datetime import datetime, timezone, timedelta
import os, json, traceback
import requests
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv() 

app = Flask(__name__)

app.config.update(
    MYSQL_HOST='localhost',
    MYSQL_USER='root',
    MYSQL_PASSWORD='',
    MYSQL_DB='smartgarden',
    MYSQL_CURSORCLASS='DictCursor'
)
mysql = MySQL(app)

openai_client = None
try:
    openai_client = OpenAI(
        api_key=os.environ.get("OPENAI_API_KEY"),
        base_url=os.environ.get("OPENAI_BASE_URL")
    )
except Exception as e:
    print(f"[WARN] OpenAI client không khởi tạo được: {e}")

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
    global PENDING_BUFFER
    with open(FAILED_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    PENDING_BUFFER += 1

def _count_failed_file():
    if not os.path.exists(FAILED_LOG):
        return 0
    count = 0
    with open(FAILED_LOG, "r", encoding="utf-8") as f:
        for _ in f:
            count += 1
    return count

def _try_insert_row(cur, rec):
    cur.execute("""
        INSERT INTO sensor_logs(timestamp, temperature, humidity, soil_moisture, light_state, pump_on)
        VALUES (%s, %s, %s, %s, %s, %s)
    """, (
        rec["timestamp"], rec["temperature"], rec["humidity"],
        rec["soil_moisture"], rec["light_state"], rec["pump_on"]
    ))

def _drain_failed(max_batch=200):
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
    except Exception:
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

@app.route("/api/weather")
def weather():
    province = request.args.get("province", "Hà Nội")
    lat = request.args.get("lat")
    lon = request.args.get("lon")
    
    try:
        if not lat or not lon:
            geocode_result = geocode_province(province)
            if not geocode_result:
                return jsonify({"error": "Không tìm thấy tọa độ cho tỉnh đã chọn"}), 404
            lat = geocode_result["lat"]
            lon = geocode_result["lon"]
        
        weather_url = (
            f"https://api.open-meteo.com/v1/forecast?"
            f"latitude={lat}&longitude={lon}"
            f"&current_weather=true&timezone=auto"
            f"&daily=weathercode,temperature_2m_min,temperature_2m_max,"
            f"precipitation_sum,precipitation_probability_max,windspeed_10m_max,uv_index_max"
        )
        
        resp = requests.get(weather_url, timeout=10)
        if not resp.ok:
            return jsonify({"error": f"Weather API error: {resp.status_code}"}), 500
        
        data = resp.json()
        return jsonify(data)
        
    except Exception as e:
        app.logger.exception("[WEATHER] Error fetching weather")
        return jsonify({"error": str(e)}), 500

def geocode_province(province_name):
    def strip_type(s):
        import re
        return re.sub(r'^\s*(tỉnh|tp\.?|thành phố)\s+', '', s, flags=re.IGNORECASE).strip()
    
    def remove_diacritics(s):
        import unicodedata
        s = unicodedata.normalize('NFD', s)
        s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
        s = s.replace('đ', 'd').replace('Đ', 'D')
        return s
    
    def normalize_name(s):
        return remove_diacritics(s).replace('-', ' ').replace('  ', ' ').strip()
    
    variants = list(set([
        province_name.strip(),
        strip_type(province_name),
        normalize_name(province_name),
        normalize_name(strip_type(province_name))
    ]))
    
    for variant in variants:
        url = (
            f"https://geocoding-api.open-meteo.com/v1/search?"
            f"name={requests.utils.quote(variant)}&count=5&language=en&format=json&country=VN"
        )
        try:
            resp = requests.get(url, timeout=5)
            if resp.ok:
                data = resp.json()
                if data.get("results"):
                    vn_results = [r for r in data["results"] if r.get("country_code") == "VN"]
                    if vn_results:
                        pick = next((r for r in vn_results if r.get("feature_code") in ["ADM1", "PPLA", "PPLC"]), vn_results[0])
                        return {
                            "lat": pick["latitude"],
                            "lon": pick["longitude"],
                            "label": f"{pick['name']}{', ' + pick['admin1'] if pick.get('admin1') else ''}"
                        }
        except:
            continue
    
    return None

@app.route("/api/chat", methods=["POST"])
def chat():
    if not openai_client:
        return jsonify({"error": "AI service not configured"}), 503

    try:
        data = request.get_json(force=True)
        msg = data.get("message", "")
        plant = data.get("plant_type", "cây rau ăn lá")
        province = data.get("province", "Hà Nội")
        history = data.get("history", [])

        cur = mysql.connection.cursor()
        cur.execute("""SELECT temperature, humidity, soil_moisture, light_state, pump_on, timestamp
                       FROM sensor_logs ORDER BY timestamp DESC LIMIT 1""")
        sensor = cur.fetchone()

        weather = None
        try:
            from urllib.parse import quote
            url = f"https://geocoding-api.open-meteo.com/v1/search?name={quote(province)}&count=1&country=VN"
            r = requests.get(url, timeout=5)
            if r.ok and r.json().get("results"):
                lat = r.json()["results"][0]["latitude"]
                lon = r.json()["results"][0]["longitude"]
                wurl = (f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
                        f"&current_weather=true&timezone=auto"
                        f"&daily=temperature_2m_min,temperature_2m_max,precipitation_sum,uv_index_max")
                w = requests.get(wurl, timeout=5)
                if w.ok:
                    weather = w.json()
        except:
            pass

        context = build_ai_context(sensor, weather, plant, province)

        messages = [
            {"role": "system", "content": f"""Bạn là chuyên gia nông nghiệp thông minh cho hệ thống SmartGarden.
Nhiệm vụ: đưa ra hướng dẫn chăm sóc cây dựa trên dữ liệu cảm biến và dự báo thời tiết.

{context}

QUY TẮC FORMAT:
1. Sử dụng **text** để in đậm
2. Mỗi lời khuyên bắt đầu bằng "- " và TAG đơn giản:
   - [URGENT] cho hành động cần làm ngay
   - [WATER] cho tưới nước
   - [LIGHT] cho ánh sáng
   - [RAIN] cho mưa
   - [PROTECT] cho phòng bệnh
   - [NUTRIENT] cho bón phân
3. Trả lời ngắn gọn, tiếng Việt

Ví dụ cho câu trả lời:

Đưa ra **một lời nói tóm gọn nhất về tình hình hiện tại**.

**Khuyến nghị:**
- [URGENT] Mô tả hành động khẩn cấp nếu có
- [WATER] Lời khuyên về nước tưới (nếu cần)
- [LIGHT] Lời khuyên về ánh sáng (nếu cần)
- [RAIN] Lời khuyên liên quan mưa/thoát nước (nếu cần)
- [PROTECT] Khuyến nghị phòng bệnh/nấm/sâu (nếu cần)
- [NUTRIENT] Khuyến nghị về phân bón hoặc dưỡng chất (nếu cần)
"""}
        ]

        if history: messages.extend(history[-10:])
        messages.append({"role": "user", "content": msg})

        model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
        resp = openai_client.chat.completions.create(
            model=model, messages=messages, temperature=0.7, max_tokens=600
        )
        text = resp.choices[0].message.content
        return jsonify({"success": True, "message": text, "context": {"sensor": sensor, "has_weather": bool(weather)}})
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500

def build_ai_context(sensor, weather, plant, province):
    c = [f"LOẠI CÂY TRỒNG: {plant}", f"ĐỊA ĐIỂM: {province}"]
    if sensor:
        c.append("\nDỮ LIỆU CẢM BIẾN:")
        c.append(f"- Nhiệt độ: {sensor['temperature']}°C")
        c.append(f"- Độ ẩm không khí: {sensor['humidity']}%")
        c.append(f"- Độ ẩm đất: {sensor['soil_moisture']}%")
        c.append(f"- Ánh sáng: {'Có' if sensor['light_state']==1 else 'Không'}")
        c.append(f"- Bơm: {'Đang chạy' if sensor['pump_on']==1 else 'Tắt'}")
    if weather and weather.get("daily"):
        d = weather["daily"]
        c.append("\nDỰ BÁO 3 NGÀY TỚI:")
        for i in range(min(3,len(d["time"]))):
            c.append(f"- {d['time'][i]}: {d['temperature_2m_min'][i]}–{d['temperature_2m_max'][i]}°C, mưa {d['precipitation_sum'][i]} mm, UV {d['uv_index_max'][i]}")
    return "\n".join(c)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
