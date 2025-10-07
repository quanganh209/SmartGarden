#define BLYNK_TEMPLATE_ID "TMPL69GzBWqO2"
#define BLYNK_TEMPLATE_NAME "SmartGarden"
#define BLYNK_DEVICE_NAME "Quanganh209"
#define BLYNK_AUTH_TOKEN "imgIdLUJJ53WWC2VMThpfAE_z0fhBr7m"

#include <Adafruit_GFX.h>
#include <Adafruit_ST7735.h>
#include <SPI.h>
#include <DHT.h>
#include <WiFi.h>
#include <BlynkSimpleEsp32.h>

// ===== [WEB] Thêm 2 thư viện để gửi dữ liệu & thời gian =====
#include <HTTPClient.h>   // [WEB]
#include <time.h>         // [WEB]

// ===== [WEB] Cấu hình API của server Flask (đổi IP theo máy bạn) =====
#define API_BASE  "http://10.82.153.182:5000"
   // VD: http://<IP_PC>:5000   [WEB]
#define API_INGEST "/api/ingest"               // endpoint nhận dữ liệu     [WEB]
#define TZ_OFFSET  (7 * 3600)                  // GMT+7 (giây)              [WEB]

#define CAMBIEN_NHIET_DO_PIN 4
#define CAMBIEN_NHIET_DO DHT22
DHT camBienNhietDo(CAMBIEN_NHIET_DO_PIN, CAMBIEN_NHIET_DO);

#define MANHINH_CS 5
#define MANHINH_RST 22
#define MANHINH_DC 21
Adafruit_ST7735 manHinh = Adafruit_ST7735(MANHINH_CS, MANHINH_DC, MANHINH_RST);

#define CAMBIEN_ANH_SANG_PIN 32
#define CAMBIEN_DO_AM_DAT_PIN 34

#define RELAY_PIN 33

char auth[] = "imgIdLUJJ53WWC2VMThpfAE_z0fhBr7m";
char ssid[] = "quanganh209";
char pass[] = "123456789";

float lastNhietDo = -1, lastDoAm = -1, lastDoAmDat = -1;
String lastTinNhanAnhSang = "";
String lastTrangThaiMayBom = "";

// =================== OVERRIDE 1 NÚT V4 ===================
// (giữ nguyên như bạn đang dùng)
bool overrideActive = false;   // true = đang MANUAL (đã có lệnh tay)
bool overrideState  = false;   // trạng thái bơm theo lệnh tay (V4)

inline void setPump(bool on) { digitalWrite(RELAY_PIN, on ? HIGH : LOW); }
inline bool pumpIsOn() { return digitalRead(RELAY_PIN) == HIGH; }

BLYNK_WRITE(V4) {
  int v = param.asInt();     // 0/1 từ app
  overrideActive = true;     // bật chế độ MANUAL
  overrideState  = (v == 1); // lưu trạng thái mong muốn
  setPump(overrideState);    // thi hành ngay rơ-le
}

BLYNK_CONNECTED() {
  Blynk.syncVirtual(V4);
}

// =================== [THÊM] Phần CALIB & QUY ĐỔI ẨM ĐẤT ===================
// Ngưỡng auto (giữ nguyên logic bạn đang dùng)
const int SOIL_ON_THRESHOLD  = 20;  // <=20%: bật bơm
const int SOIL_OFF_THRESHOLD = 60;  // >=60%: tắt bơm

// ✳️ Điền 2 mốc sau khi đo thực tế (xem log Serial bên dưới rồi cập nhật lại):
int ADC_DRY = 3560;  // ADC khi KHÔ (không khí/đất khô)
int ADC_WET = 1800;  // ADC khi ƯỚT (nhúng nước/đất rất ướt)

// Lấy trung bình nhiều mẫu để giảm nhiễu
int readSoilADC(uint8_t pin, int samples = 20) {        // [THÊM]
  long sum = 0;
  for (int i = 0; i < samples; i++) {
    sum += analogRead(pin);
    delayMicroseconds(1500);
  }
  return (int)(sum / samples);
}

// Quy đổi ADC -> phần trăm ẩm 0..100 theo 2 mốc DRY/WET (tự xử lý chiều)  [THÊM]
int soilPercentFromADC(int adc) {
  long num = (long)(adc - ADC_DRY) * 100L;
  long den = (long)(ADC_WET - ADC_DRY); // nếu DRY > WET thì den âm (auto đảo chiều)
  if (den == 0) return 0;
  long p = num / den;                   // p = 0 tại DRY, p = 100 tại WET
  if (p < 0)   p = 0;
  if (p > 100) p = 100;
  return (int)p;
}
// ==========================================================================

// ===== [WEB] Tạo timestamp ISO-8601 GMT+7 (không làm treo nếu NTP lỗi) =====
String iso8601Now() {                                                      // [WEB]
  time_t now = time(nullptr);
  struct tm tinfo;
  localtime_r(&now, &tinfo); // đã bù TZ_OFFSET nếu NTP ok
  char buf[32];
  strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%S%z", &tinfo);
  String s(buf);
  if (s.length() >= 5) s = s.substring(0, s.length()-2) + ":" + s.substring(s.length()-2);
  return s;
}

// ===== [WEB] Gửi dữ liệu sang server Flask/MySQL bằng HTTP POST ============
void sendToAPI(float nhietDo, float doAmKK, float doAmDatPct, int lightState, bool pumpOn) {  // [WEB]
  if (WiFi.status() != WL_CONNECTED) return;

  HTTPClient http;
  String url = String(API_BASE) + String(API_INGEST);
  http.begin(url);
  http.addHeader("Content-Type", "application/json");

  String body = "{";
  body += "\"timestamp\":\"" + iso8601Now() + "\",";
  body += "\"temperature\":" + String(nhietDo, 2) + ",";
  body += "\"humidity\":" + String(doAmKK, 2) + ",";
  body += "\"soil_moisture\":" + String(doAmDatPct, 0) + ",";
  body += "\"light_state\":" + String(lightState) + ",";
  body += "\"pump_on\":" + String(pumpOn ? 1 : 0);
  body += "}";

  int code = http.POST(body);
  // Serial.printf("[HTTP] POST %s => %d\n", url.c_str(), code); // debug nếu cần
  http.end();
}
// ==========================================================================

void setup() {
  Serial.begin(115200);
  camBienNhietDo.begin();

  manHinh.initR(INITR_BLACKTAB);
  manHinh.fillScreen(ST7735_BLACK);
  manHinh.setTextColor(ST7735_WHITE);
  manHinh.setTextSize(1);
  manHinh.setCursor(0, 0);
  manHinh.println("Bat dau...");

  pinMode(CAMBIEN_ANH_SANG_PIN, INPUT);
  pinMode(CAMBIEN_DO_AM_DAT_PIN, INPUT);
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, LOW);

  // [THÊM] Mở dải đo ADC để đọc ~0..3.2V (rất quan trọng trên ESP32)
  analogReadResolution(12);
  analogSetPinAttenuation(CAMBIEN_DO_AM_DAT_PIN, ADC_11db);

  WiFi.begin(ssid, pass);
  WiFi.setSleep(false);

  Serial.print("Connecting to WiFi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(1000);
    Serial.print(".");
  }
  Serial.println("Connected to WiFi");

  Blynk.begin(auth, ssid, pass);
  while (!Blynk.connected()) {
    Serial.print(".");
    delay(1000);
  }
  Serial.println("Connected to Blynk");

  // ===== [WEB] NTP có timeout (không treo nếu mạng chặn NTP) =====
  configTime(TZ_OFFSET, 0, "pool.ntp.org", "time.nist.gov");   // [WEB]
  time_t now = time(nullptr);                                   // [WEB]
  int tries = 0;                                                // [WEB]
  while (now < 1000000000 && tries < 10) {                      // [WEB]
    delay(1000); now = time(nullptr); tries++;                  // [WEB]
  }                                                             // [WEB]
  // ============================================================
}

void loop() {

  Blynk.run();

  float nhietDo = camBienNhietDo.readTemperature();
  float doAm = camBienNhietDo.readHumidity();

  int trangThaiAnhSang = digitalRead(CAMBIEN_ANH_SANG_PIN);
  String tinNhanAnhSang = (trangThaiAnhSang == LOW) ? "Sang" : "Toi";

  // ===== [SỬA] Đọc ẩm đất: dùng calib + trung bình mẫu thay cho map(0..4095) =====
  int giaTriDoAmDatADC = readSoilADC(CAMBIEN_DO_AM_DAT_PIN, 20);     // [THÊM]
  float doAmDat = soilPercentFromADC(giaTriDoAmDatADC);               // [THÊM]
  if (doAmDat < 10) doAmDat = 0; // giữ “anti-noise” của bạn

  // In log để bạn ghi lại 2 mốc chính xác rồi điền vào ADC_DRY/ADC_WET
  Serial.print("ADC: "); Serial.print(giaTriDoAmDatADC);
  Serial.print(" -> Soil%: "); Serial.println(doAmDat);

  // ================== ĐIỀU KHIỂN BƠM (giữ nguyên style của bạn) ==================
  if (doAmDat <= 20) {
    digitalWrite(RELAY_PIN, HIGH);
  }
  if (doAmDat >= 60) {
    digitalWrite(RELAY_PIN, LOW);
  }

  // Phản chiếu trạng thái thật của bơm về app V4 (để bạn vẫn có thể điều khiển tay)
  static int lastMirror = -1;
  int mirrorState = (digitalRead(RELAY_PIN) == HIGH) ? 1 : 0;
  if (mirrorState != lastMirror) {
    Blynk.virtualWrite(V4, mirrorState);
    lastMirror = mirrorState;
  }

  String trangThaiMayBom = (digitalRead(RELAY_PIN) == HIGH) ? "Dang chay" : "Tat";

  // ================== GỬI BLYNK (giữ nguyên tối đa) ==================
  if (nhietDo != lastNhietDo) { Blynk.virtualWrite(V0, nhietDo); lastNhietDo = nhietDo; }
  if (doAm   != lastDoAm)     { Blynk.virtualWrite(V1, doAm);    lastDoAm    = doAm; }
  if (tinNhanAnhSang != lastTinNhanAnhSang) {
    Blynk.virtualWrite(V2, (tinNhanAnhSang == "Sang") ? "Trời sáng" : "Tối");
    lastTinNhanAnhSang = tinNhanAnhSang;
  }
  if (doAmDat != lastDoAmDat) { Blynk.virtualWrite(V3, doAmDat); lastDoAmDat = doAmDat; }
  if (trangThaiMayBom != lastTrangThaiMayBom) {
    Blynk.virtualWrite(V9, (trangThaiMayBom == "Dang chay") ? "Đang chạy" : "Đang tắt");
    lastTrangThaiMayBom = trangThaiMayBom;
  }

  // ================== MÀN HÌNH (giữ nguyên) ==================
  manHinh.fillScreen(ST7735_BLACK);
  manHinh.setTextSize(1);
  manHinh.setCursor(0, 0);
  manHinh.print("Nhiet do: "); manHinh.print(nhietDo); manHinh.println(" C");
  manHinh.setCursor(0, 16);
  manHinh.print("Do am: "); manHinh.print(doAm); manHinh.println(" %");
  manHinh.setCursor(0, 32);
  manHinh.print("Dieu kien sang: "); manHinh.println(tinNhanAnhSang);
  manHinh.setCursor(0, 48);
  manHinh.print("Do am dat: "); manHinh.print(doAmDat); manHinh.println(" %");
  manHinh.setCursor(0, 64);
  manHinh.print("May bom: "); manHinh.println(trangThaiMayBom);

  String trangThaiWifi = (WiFi.status() == WL_CONNECTED) ? "WiFi: Connected" : "WiFi: Disconnected";
  String trangThaiBlynk = (Blynk.connected()) ? "Blynk: Connected" : "Blynk: Disconnected";
  manHinh.setCursor(0, 80);
  manHinh.print(trangThaiWifi + " / " + trangThaiBlynk);

  // ===== [WEB] Gửi dữ liệu về server mỗi ~15 giây (không ảnh hưởng logic gốc) =====
  static unsigned long lastPost = 0;                                     // [WEB]
  if (millis() - lastPost >= 1000) {                                    // [WEB]
    int lightStateInt = (tinNhanAnhSang == "Sang") ? 1 : 0;              // [WEB]
    bool pumpOn = (digitalRead(RELAY_PIN) == HIGH);                      // [WEB]
    sendToAPI(nhietDo, doAm, doAmDat, lightStateInt, pumpOn);            // [WEB]
    lastPost = millis();                                                 // [WEB]
  }                                                                      // [WEB]
  // =========================================================================

  delay(1000);
}
