# DATN IoT Server — ThingsBoard CE + Cloud MQTT Bridge + ngrok

Hệ thống máy chủ **ThingsBoard Community Edition** chạy bằng **Docker & Docker Compose**, tích hợp sẵn **Cloud MQTT Bridge (`tb-mqtt-bridge`)** và **ngrok** để:

- **Thiết bị IoT (STM32 + Module SIM A7670C)** gửi dữ liệu cảm biến qua **MQTT** tới Cloud Broker cố định (`broker.emqx.io:1883`) — không cần mở port router hay trả phí VPS/ngrok TCP.
- **Server (`tb-mqtt-bridge`)** tự động đồng bộ cấu hình & thiết bị từ **ThingsBoard**, nhận dữ liệu từ Cloud MQTT và đẩy vào **ThingsBoard PostgreSQL (`tb-data`)**.
- **App Android & Web UI** truy cập từ bất kỳ mạng nào (4G/Wi-Fi) qua link public HTTPS của **ngrok**.

---

## 1. Kiến trúc hệ thống

```text
[STM32 + SIM A7670C]
        │  MQTT TCP (port 1883, host & topic cố định)
        ▼
[Cloud MQTT Broker: broker.emqx.io]
        ▲  Subscribe outbound (datn/letienduc029/+/telemetry)
        │
[tb-mqtt-bridge (Python)] ──(REST / MQTT nội bộ Docker)──▶ [ThingsBoard CE + PostgreSQL (tb-data)]
                                                                        ▲
[App Android / Web UI] ◀──────────────(HTTPS via ngrok :9090)───────────┘
```

---

## 2. Yêu cầu hệ thống

- **Docker** và **Docker Compose** (`docker compose` v2+):
  - Windows / macOS: [Docker Desktop](https://www.docker.com/products/docker-desktop/).
  - Linux (VPS): Docker Engine + Docker Compose plugin.
- **Git** để clone mã nguồn.
- **ngrok** (nếu public server chạy trên máy cá nhân ra Internet).
- *(Tùy chọn)* **PowerShell** (có sẵn trên Windows) để chạy script giả lập cảm biến.
- *(Tùy chọn)* **Android SDK Platform Tools (`adb`)** nếu test App trên điện thoại cắm cáp USB qua `connect_phone.bat`.

---

## 3. Cấu trúc thư mục

| Thành phần | Mô tả |
|---|---|
| `docker-compose.yml` | Khai báo 2 service chính: `thingsboard` (`thingsboard/tb-postgres:latest`, queue `in-memory`, volume `tb-data` & `tb-logs`) và `mqtt-bridge` (`tb-mqtt-bridge`). |
| `compose.signup.yml` | Khai báo thêm `signup` và `signup-gateway` (Nginx port `9091`) phục vụ đăng ký tài khoản & reverse proxy vào ThingsBoard. |
| `mqtt_bridge/bridge.py` | Service Python đồng bộ Connectivity & toàn bộ Device (`Access Token` và `MQTT Basic`) từ ThingsBoard DB, subscribe Cloud MQTT (`broker.emqx.io`) và chuyển tiếp 2 chiều (Telemetry, Attributes, OTA). |
| `mqtt_bridge/Dockerfile` | Image `python:3.12-slim` cài `paho-mqtt` cho `tb-mqtt-bridge`. |
| `.env.example` | File mẫu cấu hình cổng ThingsBoard, Cloud MQTT Broker và tài khoản đồng bộ. |
| `.gitignore` | Loại trừ `.env`, log và thư mục dữ liệu cục bộ khỏi Git. |
| `start.bat` | Script khởi chạy trọn bộ trên Windows: tự bật Docker Desktop (nếu tắt), chạy `docker compose -f docker-compose.yml -f compose.signup.yml up -d --build` và mở `ngrok` trỏ vào cổng `9091`. |
| `stop.bat` | Script dừng toàn bộ hệ thống trên Windows (`taskkill ngrok.exe` + `docker compose down`). |
| `simulate_sensors.bat` | Script Windows chạy giả lập dữ liệu cảm biến gửi lên ThingsBoard. |
| `simulate_sensors.ps1` | Script PowerShell gửi ngẫu nhiên 8 thông số (`temp`, `humi`, `ph`, `n`, `p`, `k`, `water`, `ec`) mỗi 3 giây qua HTTP API. |
| `connect_phone.bat` | Script chạy `adb reverse` chuyển tiếp cổng `9090` và `1884` cho điện thoại Android cắm USB. |

---

## 4. Cài đặt & Khởi chạy nhanh

### Bước 1: Clone repository

```bash
git clone https://github.com/letienduc080404/Server_DATN.git
cd Server_DATN
```

### Bước 2: Tạo file `.env`

Copy từ `.env.example`:

- **Windows (CMD / PowerShell):**
  ```bat
  copy .env.example .env
  ```
- **Linux / macOS:**
  ```bash
  cp .env.example .env
  ```

Các biến cấu hình chính trong `.env`:

```env
# Cổng ThingsBoard
TB_PORT=9090
TB_MQTT_PORT=1884
TB_COAP_PORT=5683

# Cloud MQTT Broker -> ThingsBoard Bridge
CLOUD_MQTT_HOST=broker.emqx.io
CLOUD_MQTT_PORT=1883
CLOUD_MQTT_USERNAME=
CLOUD_MQTT_PASSWORD=
CLOUD_MQTT_TLS=false
CLOUD_MQTT_TOPIC=datn/letienduc029/+/telemetry

# Tự động đồng bộ Connectivity & toàn bộ Device/Credentials từ ThingsBoard DB
TB_SYSADMIN_USER=sysadmin@thingsboard.org
TB_SYSADMIN_PASS=sysadmin
TB_SYNC_INTERVAL_SEC=30
TB_DEFAULT_DEVICE_TOKEN=A1_TEST_TOKEN
```

> *Ghi chú cổng MQTT `1884`:* Cổng MQTT nội bộ của ThingsBoard được map ra `1884:1883` trên máy host. Nếu muốn dùng cổng `1883`, có thể đổi `TB_MQTT_PORT=1883` trong `.env`.

### Bước 3: Cài đặt & cấu hình `ngrok` (làm 1 lần trên Windows)

1. Cài đặt `ngrok` và cập nhật lên phiên bản mới nhất (bản `winget` mặc định có thể cũ và báo `ERR_NGROK_121`):
   ```powershell
   winget install --id Ngrok.Ngrok --source winget
   ngrok update
   ```
2. Đăng nhập [ngrok Dashboard](https://dashboard.ngrok.com/get-started/your-authtoken) lấy **Authtoken** và lưu vào cấu hình:
   ```powershell
   ngrok config add-authtoken <NGROK_AUTHTOKEN>
   ```
3. *(Nếu mạng Wi-Fi/trường học chặn cổng 80 khiến `ngrok` báo lỗi `timed out fetching CRL`)*: mở file `%LOCALAPPDATA%\ngrok\ngrok.yml` và thêm dòng sau ở cuối:
   ```yaml
   crl_noverify: true
   ```

### Bước 4: Khởi chạy toàn bộ hệ thống

- **Trên Windows (1 click):** Chạy `start.bat`. Script sẽ tự động:
  1. Kiểm tra Docker và tự mở Docker Desktop (nếu chưa chạy).
  2. Chạy `docker compose -f docker-compose.yml -f compose.signup.yml up -d --build` để bật `thingsboard`, `tb-mqtt-bridge`, `signup` và `signup-gateway` (`127.0.0.1:9091`).
  3. Tắt phiên `ngrok` cũ (nếu có) và chạy `ngrok http http://127.0.0.1:9091 --url=https://emission-entertain-deprive.ngrok-free.dev`.
- **Trên Linux / VPS (không dùng ngrok):**
  ```bash
  docker compose up -d --build
  ```
  *(Mở firewall cho các cổng `9090/tcp`, `1884/tcp`, `5683/udp` nếu kết nối trực tiếp từ bên ngoài).*

> *Lưu ý:* Lần chạy đầu tiên ThingsBoard cần **1 – 3 phút** để khởi tạo cơ sở dữ liệu PostgreSQL. Theo dõi log bằng:
> ```bash
> docker compose logs -f
> ```

---

## 5. Truy cập Web UI & Tài khoản mặc định

- **Local:** `http://localhost:9090`
- **Public qua ngrok:** URL `https://<domain>.ngrok-free.dev` hiện trên cửa sổ `start.bat` (hoặc xem tại `http://127.0.0.1:4040`).

| Vai trò | Email | Mật khẩu mặc định |
|---|---|---|
| **System Administrator** | `sysadmin@thingsboard.org` | `sysadmin` |
| **Tenant Administrator** | `tenant@thingsboard.org` | `tenant` |
| **Customer User** | `customer@thingsboard.org` | `customer` |

> **Bảo mật:** Khi deploy lên môi trường Internet/VPS, hãy đổi mật khẩu mặc định của các tài khoản quản trị. Nếu tạo thêm Tenant riêng (ví dụ *Nông trại*), nhớ đăng nhập bằng đúng tài khoản Tenant sở hữu thiết bị để xem được dữ liệu của thiết bị đó.

---

## 6. Cơ chế hoạt động của `tb-mqtt-bridge` (Cloud MQTT → ThingsBoard DB)

Service `tb-mqtt-bridge` (`mqtt_bridge/bridge.py`) chạy song song cùng ThingsBoard và thực hiện tự động 2 việc:

1. **Đồng bộ Connectivity Settings vào ThingsBoard:**
   Cập nhật `System Settings → Connectivity → MQTT` thành `CLOUD_MQTT_HOST:CLOUD_MQTT_PORT` (`broker.emqx.io:1883`), giúp hộp thoại *Check connectivity* khi tạo Device mới hiển thị đúng địa chỉ Cloud MQTT thay vì địa chỉ ngrok.
2. **Đồng bộ toàn bộ Device & Credentials từ ThingsBoard DB:**
   Định kỳ mỗi `TB_SYNC_INTERVAL_SEC` (mặc định `30s`), Bridge quét toàn bộ Tenant và Device trên ThingsBoard (hỗ trợ cả **Access Token** lẫn **MQTT Basic**):
   - Khi nhận JSON tại `datn/letienduc029/<KEY>/telemetry` trên `broker.emqx.io:1883`, Bridge tự tra `<KEY>` theo **Access Token**, **Tên Device**, **MQTT Basic Username** hoặc **Client ID**.
   - Nếu là Device **Access Token**: đẩy qua `POST http://thingsboard:9090/api/v1/<ACCESS_TOKEN>/telemetry`.
   - Nếu là Device **MQTT Basic**: tự kết nối `thingsboard:1883` bằng đúng `clientId / userName / password` của thiết bị đó và publish lên `v1/devices/me/telemetry`.
   - Toàn bộ dữ liệu được ThingsBoard lưu vào PostgreSQL trong Docker volume `tb-data`.
3. **Chuyển tiếp 2 chiều Shared Attributes & OTA Firmware (`.bin`):**
   - `datn/letienduc029/<KEY>/attributes` và `.../attributes/request/+` ↔ ThingsBoard `v1/devices/me/attributes...`
   - `datn/letienduc029/<KEY>/fw/request/+/chunk/+` ↔ ThingsBoard `v2/fw/response/+/chunk/+` (truyền nguyên vẹn từng mảnh nhị phân `.bin` xuống thiết bị).

### Cấu hình phía Firmware (STM32 + SIM A7670C)

Trong `FirmWare/DoAn/Core/Inc/app_config.h`:

```c
#define APP_TB_SERVER_HOST              "broker.emqx.io"
#define APP_TB_SERVER_PORT              1883U
#define APP_TB_CLIENT_ID                "datn_letienduc029_<TEN_THIET_BI>"
#define APP_TB_DEVICE_TOKEN             "<ACCESS_TOKEN_TREN_THINGSBOARD>"
#define APP_TB_TOPIC_TELEMETRY          "datn/letienduc029/<ACCESS_TOKEN_HOAC_TEN_DEVICE>/telemetry"
```

> **Lưu ý:** Dùng topic có tiền tố riêng (`datn/letienduc029/...`) thay vì `v1/devices/me/telemetry` trên broker công cộng `broker.emqx.io` để tránh lẫn gói tin của người dùng khác, và đặt `APP_TB_CLIENT_ID` riêng cho từng node để không bị đá kết nối lẫn nhau.

Xem log đồng bộ và gói tin đi qua Bridge:

```bash
docker compose logs -f mqtt-bridge
```

---

## 7. Kết nối App Android tới Server

Trên màn hình Đăng nhập của App Android, bấm biểu tượng cài đặt **Server URL** ở góc trên bên phải và nhập:

- **Qua Internet (4G / Wi-Fi khác mạng) — dùng ngrok:** `https://<domain>.ngrok-free.dev/`
  *(Lưu ý: nhập/dán trực tiếp URL ngrok vào ô nhập trên App. Để giữ URL không bị đổi giữa các lần chạy, lấy Static Dev Domain miễn phí tại [ngrok Domains](https://dashboard.ngrok.com/domains) và thêm `--url=https://<domain>` vào lệnh `ngrok http` trong `start.bat`).*
- **Qua máy ảo Android Emulator:** `http://10.0.2.2:9090/`
- **Qua điện thoại cắm cáp USB:** chạy `connect_phone.bat` (kiểm tra đường dẫn `adb.exe` trong file nếu SDK khác thư mục), sau đó dùng `http://127.0.0.1:9090/` trên App.
- **Qua cùng mạng Wi-Fi/LAN:** `http://<IP_LAN_MAY_TINH>:9090/`

---

## 8. Mô phỏng dữ liệu cảm biến (Simulate Sensors)

Dùng để test Dashboard và App Android khi chưa nối phần cứng thật:

1. Tạo Device trên ThingsBoard với **Access Token** là `A1_TEST_TOKEN` (hoặc truyền token riêng qua tham số `-DeviceToken`).
2. Chạy `simulate_sensors.bat` hoặc PowerShell:
   ```powershell
   .\simulate_sensors.ps1 -DeviceToken "A1_TEST_TOKEN" -ServerUrl "http://localhost:9090" -IntervalSec 3
   ```
   Script gửi ngẫu nhiên 8 trường (`temp`, `humi`, `ph`, `n`, `p`, `k`, `water`, `ec`) mỗi 3 giây.

---

## 9. Dừng & Quản lý hệ thống

- **Dừng toàn bộ (`ngrok` + `thingsboard` + `tb-mqtt-bridge`, giữ nguyên dữ liệu DB):**
  - Windows: chạy `stop.bat`
  - Terminal:
    ```bash
    docker compose down
    ```
- **Xem trạng thái / logs:**
  ```bash
  docker compose ps
  docker compose logs -f thingsboard
  docker compose logs -f mqtt-bridge
  ```
- **Reset sạch toàn bộ database từ đầu** *(cẩn trọng — xóa vĩnh viễn dữ liệu trong volume `tb-data` và `tb-logs`)*:
  ```bash
  docker compose down -v
  ```
