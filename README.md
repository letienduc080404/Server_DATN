# ThingsBoard CE Server — Đồ án Tốt nghiệp (DATN)

Cấu hình và triển khai **ThingsBoard Community Edition** sử dụng **Docker** & **Docker Compose** (kèm script hỗ trợ chạy nhanh trên Windows, giả lập dữ liệu cảm biến và kết nối thiết bị Android).

---

## 1. Yêu cầu hệ thống

- **Docker** và **Docker Compose** (`docker compose` v2+):
  - Trên Windows/macOS: cài [Docker Desktop](https://www.docker.com/products/docker-desktop/).
  - Trên Linux (VPS/Server deploy): cài Docker Engine và Docker Compose plugin.
- **Git** để clone mã nguồn.
- *(Tùy chọn)* **PowerShell** (có sẵn trên Windows) để chạy script giả lập cảm biến.
- *(Tùy chọn)* **Android SDK Platform Tools (`adb`)** nếu kết nối điện thoại Android test qua cáp USB bằng `connect_phone.bat`.

---

## 2. Cấu trúc thư mục

| Thành phần | Mô tả |
|---|---|
| `docker-compose.yml` | Khai báo service `thingsboard/tb-postgres:latest` (PostgreSQL, queue `in-memory`) và `mqtt-bridge` (đồng bộ dữ liệu từ Cloud MQTT Broker về ThingsBoard). |
| `mqtt_bridge/` | Service Python tự động subscribe dữ liệu từ Cloud MQTT Broker (`broker.emqx.io` / `test.mosquitto.org` / `mqtt.flespi.io`...) và đẩy vào ThingsBoard. |
| `.env.example` | File mẫu biến môi trường cấu hình cổng kết nối và Cloud MQTT Broker. |
| `start.bat` | Script khởi chạy trọn bộ trên Windows: tự kiểm tra/bật Docker Desktop, chạy `thingsboard` + `mqtt-bridge` và mở `ngrok` public. |
| `stop.bat` | Script dừng toàn bộ hệ thống trên Windows (tắt `ngrok` và `docker compose down`). |
| `ngrok.yml` | *(Tùy chọn)* Cấu hình ngrok nếu muốn chạy đồng thời HTTP (`9090`) và MQTT TCP (`1884`) khi tài khoản ngrok đã xác minh thẻ. |
| `simulate_sensors.bat` | Script Windows khởi chạy giả lập gửi dữ liệu cảm biến lên ThingsBoard. |
| `simulate_sensors.ps1` | Script PowerShell gửi telemetry (8 thông số nông nghiệp) qua HTTP API của ThingsBoard. |
| `connect_phone.bat` | Script chạy `adb reverse` chuyển tiếp cổng `9090` và `1884` để điện thoại Android cắm USB truy cập server local. |

---

## 3. Cài đặt & Khởi chạy nhanh (ThingsBoard + Cloud MQTT + ngrok)

### Bước 1: Clone repository

```bash
git clone https://github.com/letienduc029/DATN.git
cd DATN
```

### Bước 2: Tạo file cấu hình `.env`

Tạo file `.env` từ file mẫu `.env.example`:

- **Windows (CMD / PowerShell):**
  ```bat
  copy .env.example .env
  ```
- **Linux / macOS:**
  ```bash
  cp .env.example .env
  ```

Nội dung mặc định của `.env`:

```env
TB_PORT=9090
TB_MQTT_PORT=1884
TB_COAP_PORT=5683
```

- `TB_PORT=9090`: Cổng Web UI và HTTP REST API của ThingsBoard.
- `TB_MQTT_PORT=1884`: Cổng MQTT Broker map ra ngoài host (ánh xạ vào cổng `1883` trong container). *(Mặc định đặt `1884` để tránh trùng nếu máy đã chạy Mosquitto ở cổng `1883`; có thể đổi về `1883` nếu cổng đó đang trống).*
- `TB_COAP_PORT=5683`: Cổng giao thức CoAP (UDP).

> *Lưu ý khi deploy trên VPS/Cloud:* Hãy mở các cổng tương ứng (`9090/tcp`, `1884/tcp`, `5683/udp`) trên firewall / Security Group của máy chủ nếu cần kết nối từ bên ngoài.

### Bước 3: Khởi chạy toàn bộ hệ thống

- **Cách 1 (Windows — khuyên dùng):** Chạy 1 file duy nhất `start.bat`. Script sẽ tự động:
  1. Kiểm tra (và mở) Docker Desktop nếu chưa chạy.
  2. Chạy `docker compose up -d --build` để bật **ThingsBoard** và **Cloud MQTT Bridge** (`tb-mqtt-bridge`).
  3. Mở **ngrok public** (`ngrok http 9090`) và hiện link `https://...ngrok-free.dev` ngay trên màn hình.
- **Cách 2 (Windows / Linux / VPS chỉ chạy Docker):**
  ```bash
  docker compose up -d --build
  ```

> *Lưu ý:* Lần khởi động đầu tiên sẽ mất khoảng **1 – 3 phút** để tải image, khởi tạo database PostgreSQL và các service của ThingsBoard.
>
> Theo dõi tiến trình khởi động bằng lệnh:
> ```bash
> docker compose logs -f
> ```

---

## 4. Truy cập Web UI & Tài khoản mặc định

- **Local:** `http://localhost:9090`
- **VPS/Server:** `http://<IP_HOAC_DOMAIN_SERVER>:9090`

### Tài khoản mặc định của ThingsBoard CE

| Vai trò | Email | Mật khẩu |
|---|---|---|
| **System Administrator** (Quản trị hệ thống) | `sysadmin@thingsboard.org` | `sysadmin` |
| **Tenant Administrator** (Quản trị viên Tenant) | `tenant@thingsboard.org` | `tenant` |
| **Customer User** (Khách hàng mẫu) | `customer@thingsboard.org` | `customer` |

> **Khuyến nghị bảo mật:** Khi deploy lên môi trường thực tế (VPS/Internet), hãy đăng nhập và **đổi mật khẩu tất cả tài khoản mặc định** ngay lập tức.

---

## 5. Mô phỏng dữ liệu cảm biến (Simulate Sensors)

Dự án đi kèm bộ script giúp kiểm thử luồng nhận dữ liệu telemetry theo thời gian thực mà chưa cần phần cứng thật:

1. Trên giao diện Web ThingsBoard (tài khoản Tenant), tạo một Device (ví dụ: `Test Device A1`) và đặt **Access Token** là `A1_TEST_TOKEN` (hoặc dùng token riêng của bạn).
2. Chạy file `simulate_sensors.bat` trên Windows, hoặc chạy trực tiếp PowerShell với tham số tùy chỉnh:

```powershell
.\simulate_sensors.ps1 -DeviceToken "A1_TEST_TOKEN" -ServerUrl "http://localhost:9090" -IntervalSec 3
```

- Script tự động gửi ngẫu nhiên **8 thông số cảm biến** (`temp`, `humi`, `ph`, `n`, `p`, `k`, `water`, `ec`) định kỳ mỗi 3 giây tới endpoint `/api/v1/<DeviceToken>/telemetry`.
- Nhấn `Ctrl + C` để dừng mô phỏng.

---

## 6. Kết nối từ App Android tới Server

- **Android Emulator:** dùng URL `http://10.0.2.2:9090/`
- **Điện thoại thật (cùng mạng Wi-Fi/LAN):** dùng IP mạng LAN của máy chạy server, ví dụ `http://<IP_LAN_MAY_TINH>:9090/`
- **Điện thoại thật qua cáp USB (`adb reverse`):**
  1. Bật *USB Debugging* trên điện thoại và cắm cáp USB vào máy tính.
  2. Kiểm tra đường dẫn `ADB` trong `connect_phone.bat` (mặc định trỏ tới `C:\Users\letie\AppData\Local\Android\Sdk\platform-tools\adb.exe`, hãy sửa lại nếu SDK máy bạn nằm ở thư mục khác).
  3. Chạy `connect_phone.bat` để chuyển tiếp cổng `9090` và `1884`.
  4. Trên App Android, kết nối tới `http://localhost:9090/`.
- **Deploy trên VPS/Cloud:** dùng URL `http://<IP_HOAC_DOMAIN_SERVER>:9090/`

*(Trên màn hình Đăng nhập của App Android có thể đổi trực tiếp Server URL ở biểu tượng cài đặt góc trên bên phải).*

---

## 7. Nhận dữ liệu từ Module SIM qua Cloud MQTT Broker miễn phí (Không cần mở port / thẻ ngrok)

Mô hình kết hợp giúp **thiết bị IoT (STM32 + SIM A7670C)** gửi MQTT qua Internet với **host/port cố định**, còn **App Android** lấy dữ liệu từ **ThingsBoard Server** qua `ngrok http`:

```text
[STM32 + SIM A7670C] ──(MQTT TCP :1883)──▶ [Cloud MQTT Broker (broker.emqx.io)]
                                                         ▲ (Subscribe outbound)
[App Android / Web]   ◀──(HTTPS via ngrok)── [ThingsBoard] ◀── [tb-mqtt-bridge]
```

- **Không cần `ngrok tcp` hay thẻ thanh toán**, không bị đổi port mỗi lần tắt/bật máy chủ.
- Service `tb-mqtt-bridge` trong `docker-compose.yml` tự động:
  1. **Đồng bộ cấu hình Connectivity của ThingsBoard** (`System Settings -> Connectivity -> MQTT`) sang đúng `CLOUD_MQTT_HOST:CLOUD_MQTT_PORT` (`broker.emqx.io:1883`), nên khi tạo Device mới trên Web UI sẽ hiển thị đúng địa chỉ Cloud MQTT đang chạy.
  2. **Đồng bộ toàn bộ danh sách Device & Credentials từ cơ sở dữ liệu ThingsBoard** (hỗ trợ cả `Access Token` lẫn `MQTT Basic` trên mọi Tenant), sau đó nhận JSON từ topic `datn/letienduc029/<TOKEN_HOAC_TEN_DEVICE>/telemetry` trên Cloud MQTT Broker và đẩy trực tiếp vào ThingsBoard (lưu vào PostgreSQL `tb-data`).

### Cấu hình trong `.env`

```env
CLOUD_MQTT_HOST=broker.emqx.io
CLOUD_MQTT_PORT=1883
CLOUD_MQTT_USERNAME=
CLOUD_MQTT_PASSWORD=
CLOUD_MQTT_TLS=false
CLOUD_MQTT_TOPIC=datn/letienduc029/+/telemetry

# Tự động đồng bộ Connectivity & toàn bộ Device từ ThingsBoard DB
TB_SYSADMIN_USER=sysadmin@thingsboard.org
TB_SYSADMIN_PASS=sysadmin
TB_SYNC_INTERVAL_SEC=30
TB_DEFAULT_DEVICE_TOKEN=A1_TEST_TOKEN
```

*(Bạn cũng có thể đổi `CLOUD_MQTT_HOST` sang `test.mosquitto.org`, `broker.hivemq.com`, hoặc broker riêng như `mqtt.flespi.io` / HiveMQ Cloud có username/password & TLS).*

### Cấu hình trên Firmware thiết bị IoT (`FirmWare/DoAn/Core/Inc/app_config.h`)

```c
#define APP_TB_SERVER_HOST     "broker.emqx.io"
#define APP_TB_SERVER_PORT     1883U
#define APP_TB_DEVICE_TOKEN    "A1_TEST_TOKEN"
#define APP_TB_TOPIC_TELEMETRY "datn/letienduc029/A1_TEST_TOKEN/telemetry"
```

> **Lưu ý trên broker công cộng (`broker.emqx.io`):** nên đặt topic có tiền tố riêng (như `datn/letienduc029/A1_TEST_TOKEN/telemetry`) thay vì `v1/devices/me/telemetry` để không bị lẫn gói tin của người dùng khác trên broker công cộng.

### Kiểm tra log của MQTT Bridge

```bash
docker compose logs -f mqtt-bridge
```

---

## 8. Public Server ra Internet bằng ngrok (cho App Android & Web UI)

Để **App Android** lấy thông số từ bất kỳ đâu (qua mạng 4G/Wi-Fi ngoài):

1. Cài và gắn authtoken ngrok (làm 1 lần):
   ```powershell
   winget install --id Ngrok.Ngrok --source winget
   ngrok config add-authtoken <NGROK_AUTHTOKEN>
   ```
2. Chạy `start.bat` — ThingsBoard + `mqtt-bridge` + `ngrok http 9090` sẽ tự động khởi chạy cùng lúc.
3. Lấy URL `https://<domain>.ngrok-free.app/` hiển thị trên màn hình ngrok để nhập vào mục cài đặt **Server URL** trên màn hình Đăng nhập của App Android. *(Chỉ dùng thêm `ngrok.yml` với `ngrok start --all` nếu tài khoản ngrok đã xác minh thẻ thanh toán và bạn muốn mở thêm `ngrok tcp 1884` trực tiếp).*

---

## 9. Dừng & Quản lý Container

- **Dừng server (vẫn giữ nguyên dữ liệu trong Docker volumes):**
  - Windows: chạy `stop.bat`
  - Terminal:
    ```bash
    docker compose down
    ```
- **Kiểm tra trạng thái / xem log:**
  ```bash
  docker compose ps
  docker compose logs -f thingsboard
  ```
- **Xóa toàn bộ dữ liệu và reset database từ đầu** *(cẩn trọng, không thể hoàn tác)*:
  ```bash
  docker compose down -v
  ```
