# SmartGarden - Hệ thống vườn thông minh với AI

## Tính năng

### 1. Giám sát cảm biến thời gian thực
- Nhiệt độ, độ ẩm không khí
- Độ ẩm đất
- Ánh sáng
- Trạng thái máy bơm

### 2. Dự báo thời tiết 7 ngày
- Tích hợp Open-Meteo API (không cần API key)
- Hỗ trợ tất cả tỉnh/thành phố Việt Nam
- Hiển thị nhiệt độ, lượng mưa, chỉ số UV

### 3. AI Chatbot tư vấn chăm sóc cây trồng
- Dựa trên dữ liệu cảm biến thực tế
- Kết hợp dự báo thời tiết
- Tùy chỉnh theo loại cây trồng
- Hỗ trợ OpenAI và các LLM tương thích

### 4. Biểu đồ lịch sử
- Hiển thị theo ngày/giờ/phút/giây
- Tự động cập nhật
- Xuất dữ liệu chi tiết

## Cài đặt

### 1. Cài đặt Python dependencies

```bash
cd server
pip install -r requirements.txt
```

### 2. Cấu hình MySQL/MariaDB

Database sẽ được tự động tạo khi chạy lần đầu. Đảm bảo MySQL đang chạy.

Nếu cần thay đổi cấu hình, chỉnh trong `app.py`:

```python
app.config.update(
    MYSQL_HOST='localhost',
    MYSQL_USER='root',
    MYSQL_PASSWORD='',
    MYSQL_DB='smartgarden',
)
```

### 3. Cấu hình AI Chatbot

Tạo file `.env` từ `.env.example`:

```bash
cp .env.example .env
```

#### Sử dụng OpenAI:

```bash
OPENAI_API_KEY=sk-your-openai-api-key
OPENAI_MODEL=gpt-4o-mini
```

#### Sử dụng LLM local (Ollama):

```bash
# Cài đặt Ollama: https://ollama.ai
# Chạy model: ollama run llama3

OPENAI_API_KEY=ollama
OPENAI_BASE_URL=http://localhost:11434/v1
OPENAI_MODEL=llama3
```

#### Sử dụng LLM khác (LocalAI, vLLM, LM Studio, etc.):

```bash
OPENAI_API_KEY=your-api-key-or-any-string
OPENAI_BASE_URL=http://your-llm-server:port/v1
OPENAI_MODEL=your-model-name
```

### 4. Chạy server

```bash
# Trên Windows
set OPENAI_API_KEY=sk-your-key
python app.py

# Trên Linux/Mac
export OPENAI_API_KEY=sk-your-key
python app.py
```

Hoặc tải biến môi trường từ file `.env`:

```bash
pip install python-dotenv

# Thêm vào đầu app.py:
from dotenv import load_dotenv
load_dotenv()
```

### 5. Truy cập Dashboard

Mở trình duyệt: http://localhost:5000

## API Endpoints

### Sensor Data
- `POST /api/ingest` - Nhận dữ liệu từ ESP32
- `GET /api/current` - Dữ liệu cảm biến hiện tại
- `GET /api/history` - Lịch sử dữ liệu

### Weather
- `GET /api/weather?province=Hà Nội` - Dự báo thời tiết

### AI Chatbot
- `POST /api/chat` - Chat với AI

Ví dụ request:
```json
{
  "message": "Trời sắp mưa to, tôi nên làm gì với cây rau?",
  "plant_type": "cây rau cải",
  "province": "Hà Nội",
  "history": []
}
```

## Tích hợp với ESP32

ESP32 gửi dữ liệu đến `/api/ingest` với format:

```json
{
  "timestamp": "2025-10-13T15:30:00+07:00",
  "temperature": 28.5,
  "humidity": 65.0,
  "soil_moisture": 45.0,
  "light_state": 1,
  "pump_on": 0
}
```

## License

MIT
