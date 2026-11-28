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
| `docker-compose.yml` | Khai báo service `thingsboard/tb-postgres:latest` (tích hợp PostgreSQL, queue `in-memory`) và các volume lưu trữ dữ liệu (`tb-data`, `tb-logs`). |
| `.env.example` | File mẫu biến môi trường cấu hình cổng kết nối. |
| `start.bat` | Script khởi chạy nhanh ThingsBoard trên Windows (`docker compose up -d`). |
| `stop.bat` | Script dừng ThingsBoard trên Windows (`docker compose down`). |
| `simulate_sensors.bat` | Script Windows khởi chạy giả lập gửi dữ liệu cảm biến lên ThingsBoard. |
| `simulate_sensors.ps1` | Script PowerShell gửi telemetry (8 thông số nông nghiệp) qua HTTP API của ThingsBoard. |
| `connect_phone.bat` | Script chạy `adb reverse` chuyển tiếp cổng `9090` và `1884` để điện thoại Android cắm USB truy cập server local. |

---

## 3. Cài đặt & Khởi chạy (Local / Deploy VPS)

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

### Bước 3: Khởi chạy ThingsBoard

- **Cách 1 (Windows):** Chạy trực tiếp file `start.bat`.
- **Cách 2 (Windows / Linux / VPS):** Chạy lệnh trong thư mục dự án:
  ```bash
  docker compose up -d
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

## 7. Dừng & Quản lý Container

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
