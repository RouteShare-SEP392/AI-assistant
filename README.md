# AI-assistant

RouteShare dùng NestJS để xác thực, giữ phiên Redis và điều phối chat. FastAPI cung cấp API nội bộ để diễn giải tiếng Việt. Ứng dụng mobile dùng GraphQL và JWT RouteShare hiện có.

## Chạy local

1. Chạy Redis local cho Backend và dùng cấu hình PostgreSQL/PostGIS local của RouteShare. Để tra địa điểm thật, Backend cần cấu hình dịch vụ địa điểm đang dùng cho luồng tìm chuyến.
2. Tạo một chuỗi bí mật dev ngẫu nhiên cho kết nối NestJS → FastAPI. Ví dụ, chạy lệnh dưới đây trong terminal cá nhân, rồi dùng cùng giá trị ở hai dịch vụ.

```powershell
node -e "console.log(require('node:crypto').randomBytes(32).toString('hex'))"
```

3. Trong terminal Backend, cấu hình và khởi động lại NestJS.

```powershell
$env:ASSISTANT_CHAT_ENABLED = 'true'
$env:ASSISTANT_INTERPRETER_URL = 'http://127.0.0.1:8100'
$env:ASSISTANT_INTERNAL_SECRET = '<giá trị dev vừa tạo>'
npm run start:dev
```

4. Trong repo AI-assistant, sao chép `.env.example` thành `.env` nếu chưa có. Đặt cùng giá trị `ASSISTANT_INTERNAL_SECRET` như Backend. Khi muốn thử câu tự do ngoài parser, điền thêm `OPENAI_API_KEY` và `ASSISTANT_MODEL` vào file này.

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
# Điền ASSISTANT_INTERNAL_SECRET vào .env trước khi chạy.
.\start.ps1
```

Chạy `.\start.ps1` cho các lần sau. Lệnh dùng Python trong `.venv`, nạp `.env` của repo và chạy trên `127.0.0.1:8100`.

5. Khởi động Mobile với cấu hình GraphQL đang dùng, đăng nhập rồi mở **Trợ lý AI**. Thử gửi **Tìm hai ghế đi Biên Hòa**, **Ở Bến Thành**, chọn địa điểm trên các thẻ, rồi nhập **8 giờ sáng mai**. Khi đủ tiêu chí, chat hiển thị kết quả Backend hoặc báo chưa có chuyến phù hợp. Nút **Sửa tiêu chí** đưa con trỏ về ô nhập.

## Kiểm thử

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests
```

Kết quả chuyến phụ thuộc dữ liệu local và dịch vụ địa điểm của Backend. Giá chỉ xuất hiện khi Backend trả ước tính.
