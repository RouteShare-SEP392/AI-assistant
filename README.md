# RouteShare AI Assistant

RouteShare dùng NestJS để xác thực, giữ phiên Redis và điều phối chat. FastAPI cung cấp API nội bộ để diễn giải tiếng Việt. Ứng dụng mobile dùng GraphQL và JWT RouteShare hiện có.

## Kiến trúc

```mermaid
flowchart LR
    Mobile["Expo · Trợ lý AI"] -->|"GraphQL + JWT RouteShare"| BE["NestJS · điều phối chat"]
    BE <-->|"Phiên, giới hạn lượt, xử lý retry"| Redis[("Redis")]
    BE -->|"Tra cứu, đặt chỗ, đăng chuyến"| DB[("PostgreSQL / PostGIS")]
    BE -->|"Xác minh và gợi ý địa điểm"| Places["Dịch vụ địa điểm"]
    BE -->|"POST /internal/v1/interpret"| AI["FastAPI · diễn giải tiếng Việt"]
    AI -->|"Câu tìm chuyến đơn giản"| Parser["Parser xác định"]
    AI -->|"Soạn chuyến lẻ hoặc câu cần diễn giải"| LLM["LLM provider"]
```

| Thành phần | Trách nhiệm |
| --- | --- |
| **Mobile** | Mở hoặc tiếp tục chat, gửi tin và lựa chọn, hiển thị kết quả và điều hướng theo ID do Backend trả về. |
| **NestJS** | Xác thực người dùng, áp dụng quyền truy cập, quản lý hội thoại, kiểm tra kết quả diễn giải, thực thi tìm chuyến và đọc dữ liệu. |
| **Redis** | Giữ phiên chat ngắn hạn gồm tiêu chí đang nhập, lựa chọn địa điểm, tập kết quả và trạng thái xử lý tin nhắn. |
| **FastAPI** | Diễn giải một lượt tiếng Việt thành intent, tiêu chí hoặc lý do cần làm rõ. Mỗi request mang phần ngữ cảnh cần thiết. |
| **PostgreSQL / PostGIS** | Lưu chuyến và đặt chỗ, tìm theo tuyến đã lưu và kiểm tra sức chứa trên đoạn yêu cầu. |
| **LLM provider** | Diễn giải câu tự do khi parser chưa nhận diện. Kết quả là JSON cấu trúc để NestJS kiểm tra và xử lý. |

## Mở phiên và xử lý tin nhắn

```mermaid
sequenceDiagram
    participant M as Mobile
    participant N as NestJS
    participant R as Redis
    participant F as FastAPI
    participant L as LLM provider
    M->>N: openAssistantConversation với JWT
    N->>N: Kiểm tra cờ chat và xác định chủ phiên
    N->>R: Lưu phiên mới theo tài khoản
    R-->>N: Xác nhận lưu
    N-->>M: ID và trạng thái hội thoại
    M->>N: Gửi tin hoặc lựa chọn với conversation ID và message ID
    N->>R: Kiểm tra phiên, giới hạn lượt và nhận quyền xử lý
    alt Tin nhắn đã xử lý
        R-->>N: Kết quả đã lưu
    else Lượt mới
        opt Cần diễn giải câu tự do
            N->>F: Văn bản và ngữ cảnh cần thiết
            F->>F: Kiểm tra khóa, payload và chọn phương thức diễn giải
            opt Đang soạn chuyến hoặc parser chưa nhận diện
                F->>L: Yêu cầu JSON theo hợp đồng diễn giải
                L-->>F: Kết quả diễn giải
            end
            F-->>N: Intent, tiêu chí hoặc trạng thái
        end
        N->>N: Xác minh dữ liệu và chạy nghiệp vụ tương ứng
        N->>R: Lưu trạng thái và kết quả lượt
    end
    N-->>M: Phản hồi và dữ liệu hiển thị
```

- NestJS lấy chủ phiên từ JWT. Phiên có TTL 30 phút và gắn với tài khoản. Khi đổi tài khoản, app xóa trạng thái phiên đang giữ.
- Redis dùng thao tác nguyên tử để giới hạn **10 tin mới trong 60 giây** trên mỗi tài khoản. Nếu app gửi lại cùng message ID và cùng nội dung, Backend trả kết quả đã lưu hoặc báo đang xử lý. Dùng lại ID với nội dung khác bị từ chối.
- Nút chọn địa điểm, đồng ý tra cứu và xác nhận dùng thao tác có kiểu rõ ràng. NestJS đối chiếu ID với phiên hoặc bản xem trước đang tồn tại. Câu tự do trong luồng soạn chuyến đi qua FastAPI để mô hình diễn giải. Các câu tra cứu chính chủ nhận diện chắc chắn có thể đi thẳng tới nghiệp vụ tương ứng.
- Nếu Redis không ghi được phiên, chat báo **“Trợ lý AI hiện chưa khả dụng”** ngay khi mở. Khi phiên hết hạn, app cần mở phiên mới.

## Tìm chuyến, xem lịch sử và đặt chỗ

```mermaid
flowchart TD
    Turn["Lượt chat đã được hiểu"] --> Mode{"Thao tác"}
    Mode -->|"Tìm chuyến"| Criteria{"Đủ điểm đón, điểm trả, giờ và số ghế?"}
    Criteria -->|"Thiếu hoặc chưa rõ"| Ask["Hỏi lại hoặc hiển thị lựa chọn địa điểm"]
    Ask --> Criteria
    Criteria -->|"Đã xác minh"| Search["Backend tìm trên tuyến và kiểm tra sức chứa"]
    Search --> Result["Hiển thị kết quả hoặc trạng thái không có chuyến"]
    Result -->|"Chọn chuyến"| Preview["Mở màn hình xem lại và lấy preview mới"]
    Preview -->|"Người dùng xác nhận"| Book["Backend gửi yêu cầu hoặc xác nhận đặt chỗ"]
    Book --> Detail["Mở chi tiết bằng booking ID đã lưu"]
    Mode -->|"Chuyến sắp tới, lịch sử hoặc đăng ký định kỳ"| Consent{"Người dùng đồng ý?"}
    Consent -->|"Có"| Read["Đọc dữ liệu của tài khoản và phân trang"]
    Consent -->|"Không"| Chat["Tiếp tục chat"]
    Mode -->|"Hỏi cách dùng app"| Help["NestJS trả hướng dẫn hoặc chính sách ứng dụng"]
```

Backend kiểm tra lựa chọn theo tập kết quả còn hiệu lực. App chuyển tiêu chí của kết quả được chọn sang màn hình xem lại, rồi lấy preview mới trước khi người dùng bấm xác nhận. Nếu mạng lỗi sau khi gửi, app có thể thử lại cùng `clientRequestId` để tìm lại booking đã lưu. FastAPI chỉ tham gia diễn giải. Việc tạo booking và kiểm tra ghế diễn ra trong Backend.

“Chuyến sắp tới” và “Xem lịch sử” cần sự đồng ý trước khi Backend đọc và trả thẻ riêng tư. Mặc định lấy cả chuyến do người dùng lái và đặt chỗ của họ. Yêu cầu chỉ xem một vai trò áp dụng từ truy vấn đến thẻ hiển thị. Một đăng ký định kỳ chỉ xuất hiện như đặt chỗ sắp tới khi có booking theo ngày.

## Đăng chuyến lẻ từ chat

```mermaid
flowchart TD
    Text["Tài xế nhắn yêu cầu đăng hoặc sửa chuyến"] --> Interpret["FastAPI và LLM trả intent cùng các trường cần cập nhật"]
    Interpret --> Intent{"Người dùng muốn làm gì?"}
    Intent -->|"Chuyển chủ đề"| Other["Backend xử lý yêu cầu mới"]
    Intent -->|"Đăng hoặc sửa chuyến"| Merge["Backend kiểm tra quyền, áp dụng trường hợp lệ vào bản nháp"]
    Merge --> Complete{"Đủ dữ kiện và đã chọn địa chỉ?"}
    Complete -->|"Thiếu hoặc mơ hồ"| Ask["Hỏi gộp phần còn thiếu hoặc đưa nút chọn địa chỉ"]
    Ask --> Text
    Complete -->|"Đủ"| Prepare["Kiểm tra xe, giờ, giá và xung đột lịch; tính lộ trình"]
    Prepare -->|"Cần chỉnh"| Text
    Prepare -->|"Hợp lệ"| Preview["App mở bản đồ và lịch trình xem trước"]
    Preview -->|"Quay lại sửa"| Text
    Preview -->|"Xác nhận đăng"| Confirm["Backend xác thực chủ bản xem trước và kiểm tra lại trong giao dịch"]
    Confirm --> Trip["Lưu hoặc trả lại chuyến đã lưu bằng ID ổn định"]
```

1. **Nhận diện và cập nhật bản nháp.** FastAPI gửi câu tiếng Việt kèm mục đích đang hoạt động, các trường cần thiết của bản nháp và thời điểm Việt Nam. Mô hình trả `PUBLISH_TRIP` cùng `publicationPatch` gồm các trường rõ trong lượt đó. Các giá trị đã có được giữ lại khi trường tương ứng vắng mặt. Câu “đổi sang 7 giờ tối” giữ ngày đang soạn và đề xuất 19:00. Giờ mơ hồ cần được làm rõ trước khi kiểm tra lịch. Một câu hỏi mới về xe hoặc hồ sơ được chuyển đến luồng tra cứu.
2. **Giải quyết dữ liệu tham chiếu.** NestJS đối chiếu mô tả xe với phương tiện hoạt động đã duyệt của chủ tài khoản. Địa chỉ được tra qua dịch vụ địa điểm. Tài xế chọn kết quả bằng nút trong chat. Các nhóm dữ kiện còn thiếu được hỏi trong cùng một lượt.
3. **Xem trước.** Nghiệp vụ đăng chuyến tính tuyến, giờ đến và kiểm tra điều kiện đăng, số ghế, đơn giá, lịch tài xế và phương tiện. Bản xem trước lưu theo chủ tài khoản trong Redis trong 10 phút. App dùng bản đồ Goong và lịch trình từ dữ liệu Backend trả về.
4. **Xác nhận.** Nút xác nhận gửi ID bản xem trước qua GraphQL. Backend khóa theo ID của lần đăng, kiểm tra lại bằng nghiệp vụ đăng chuyến và ghi PostgreSQL trong giao dịch. Gửi lại cùng xác nhận trả về chuyến đã lưu, kể cả sau khi Redis hết hạn. App mở chi tiết bằng ID thật sau khi nhận kết quả.

Chat hỗ trợ chuyến lẻ, hành lý và ghi chú. Tài xế có thể mở lại bản nháp hoặc chọn điểm nghỉ trên bản đồ ở màn hình xem trước. Backend kiểm tra điểm nghỉ so với tuyến gốc và tính lại lịch trình trước khi tài xế xác nhận. Chuyến định kỳ dùng luồng đăng riêng.

## Ngữ cảnh, quyền và giới hạn của mô hình

| Ranh giới | Cách áp dụng |
| --- | --- |
| **Danh tính người dùng** | GraphQL lấy chủ tài khoản từ JWT đã xác thực. Các thao tác đọc, chọn địa chỉ và xác nhận đều dùng trạng thái hoặc dữ liệu gắn với chủ đó. |
| **Xác thực dịch vụ** | FastAPI nằm trên mạng nội bộ và xác thực khóa dùng chung. Khóa dịch vụ xác thực bên gọi; quyền truy cập dữ liệu người dùng được kiểm tra trong NestJS. |
| **Ngữ cảnh có cấu trúc** | Redis giữ bản nháp và lựa chọn đang chờ riêng khỏi tin nhắn hiển thị. FastAPI xử lý từng request với ngữ cảnh kèm theo. NestJS gửi tối đa ba câu gần nhất khi cần tham chiếu tập kết quả tìm chuyến. |
| **Giới hạn đầu ra mô hình** | FastAPI kiểm tra schema, NestJS kiểm tra lại allowlist, kiểu và độ dài. Mô hình đề xuất intent và dữ kiện. Địa điểm, xe, giá áp dụng, dữ liệu hồ sơ và kết quả ghi lấy từ các dịch vụ có thẩm quyền. |
| **Đọc dữ liệu cá nhân** | NestJS truy vấn theo chủ tài khoản. Hồ sơ nhạy cảm chỉ hiện trạng thái tóm tắt. Lịch sử và chuyến sắp tới yêu cầu xác nhận đọc. |
| **Lỗi và retry** | Phản hồi timeout, lỗi provider hoặc dữ liệu sai hợp đồng có thể được quy về `UNAVAILABLE`. Chat giữ bản nháp và cho gửi lại. Với giao dịch đăng chuyến, gửi lại cùng ID xác nhận để đối chiếu chuyến đã ghi. |

Các kiểm tra này giới hạn tác động của việc hiểu sai. Chất lượng diễn giải vẫn phụ thuộc câu nói, ngữ cảnh và mô hình đang chạy. Đánh giá bằng hội thoại nhiều lượt, gồm đổi ý định giữa lúc soạn, sửa giờ sau xung đột, chọn nhầm địa chỉ, câu hỏi ngoài phạm vi và gửi lại xác nhận khi mất mạng.

## Hợp đồng HTTP của FastAPI

| Endpoint | Ý nghĩa |
| --- | --- |
| `GET /health/ready` | Trả `{"status":"ok"}` khi FastAPI phục vụ được. Kiểm tra LLM bằng một câu ngoài parser riêng. |
| `POST /internal/v1/interpret` | Nhận `text`, `vietnamNow` và ngữ cảnh tùy chọn như `activeIntent`, `draft` hoặc `publicationDraft`. NestJS gửi khóa qua `x-assistant-service-key`. |

FastAPI kiểm tra khóa trước khi đọc payload. Khóa thiếu hoặc sai trả **401**, body vượt **16 KiB** trả **413**, và body sai schema trả **422**. Payload hợp lệ trả một trong bốn trạng thái:

| Trạng thái | NestJS sử dụng |
| --- | --- |
| `INTERPRETED` | Kiểm tra intent và dữ liệu trước khi áp dụng. `publicationPatch` chỉ hợp lệ với `PUBLISH_TRIP`. |
| `AMBIGUOUS` | Hỏi lại để xác định tiêu chí còn thiếu hoặc chưa rõ. |
| `OUT_OF_SCOPE` | Hướng người dùng về chức năng RouteShare được hỗ trợ. |
| `UNAVAILABLE` | Báo chưa diễn giải được lượt đó. Các thao tác có cấu trúc và câu parser nhận diện vẫn có thể dùng. |

Một tiến trình FastAPI giới hạn tối đa **4 lượt gọi LLM đồng thời**. FastAPI đặt timeout I/O **20 giây** khi gọi provider. NestJS giới hạn toàn bộ request tới FastAPI ở **24 giây**. Phiên giữ quyền xử lý lượt trong **45 giây** để có thời gian kiểm tra nghiệp vụ và ghi kết quả sau khi nhận diễn giải. Dữ liệu gửi sang FastAPI và LLM phục vụ diễn giải câu nói. JWT, kết quả đọc lịch sử và thông tin xác thực dịch vụ không được đưa vào prompt.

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

4. Trong repo AI-assistant, sao chép `.env.example` thành `.env` nếu chưa có. Đặt cùng giá trị `ASSISTANT_INTERNAL_SECRET` như Backend. Khi thử câu tự do ngoài parser, cấu hình `ASSISTANT_MODEL` và khóa provider. Với OpenAI trực tiếp, dùng `OPENAI_API_KEY` và để trống `ASSISTANT_BASE_URL`. Với provider tương thích OpenAI, dùng `ASSISTANT_BASE_URL` và `API_KEY`. URL gốc sẽ được nối thêm `/chat/completions`.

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

## Triển khai production

```mermaid
flowchart LR
    Main["Push hoặc merge vào main"] --> Tests["Unit test và smoke test container"]
    Tests --> Registry["Publish image đã kiểm thử lên GHCR"]
    Registry --> Deploy["Job deploy dùng SHA và digest vừa publish"]
    Deploy --> OIDC["GitHub OIDC → AWS IAM"]
    OIDC --> SSM["SSM · RouteShareDeployAssistant"]
    SSM --> EC2["EC2 đọc SecureString và kéo đúng digest"]
    EC2 --> Ready{"FastAPI healthy?"}
    Ready -->|"Có"| Save["Ghi nhận digest đang chạy"]
    Ready -->|"Không"| Rollback["Thử khôi phục bản healthy trước đó"]
```

Khi hợp đồng diễn giải thay đổi, triển khai FastAPI hỗ trợ payload mới trước Backend. Sau đó phát hành Mobile nếu schema GraphQL có trường mới.

PR chạy kiểm tra và build thử. Sau khi image được publish trên `main`, job deploy tự gọi SSM và đợi kết quả. GitHub Environment `production` giới hạn deploy từ `main` và cấp hai biến `EC2_INSTANCE_ID`, `AWS_DEPLOY_ROLE_ARN`. Nếu environment có reviewer, job chờ duyệt theo cấu hình đó.

IAM role của GitHub cần tin cậy subject OIDC thực tế của repo trong environment `production`, với audience `sts.amazonaws.com`. Định dạng subject có ID dùng `repo:<org>@<owner-id>/<repo>@<repo-id>:environment:production`. Role cần quyền gửi lệnh tới document `RouteShareDeployAssistant` và EC2 đích, cùng quyền đọc kết quả lệnh. EC2 dùng instance role riêng để đọc SecureString và thông tin xác thực GHCR.

FastAPI chạy ở địa chỉ nội bộ `http://ai-assistant:8100` trên mạng Compose của Backend. Cấu hình provider nằm trong `/routeshare/production/assistant-runtime`. Backend dùng `/routeshare/production/backend-runtime` với URL nội bộ, cờ chat và cùng khóa dịch vụ. Khi cần redeploy hoặc rollback thủ công, workflow Backend nhận commit SHA và digest đã publish. [Runbook EC2, IAM và Parameter Store](https://github.com/RouteShare-SEP392/Backend/blob/main/deploy/SETUP.md#ai-assistant-rollout)

## Chẩn đoán theo điểm lỗi

| Triệu chứng | Kiểm tra |
| --- | --- |
| Mở chat báo chưa khả dụng | Kiểm tra cờ chat và kết nối Redis của tiến trình NestJS. Nếu Redis bật sau Backend và client đã hết lượt retry, khởi động lại Backend sau khi Redis sẵn sàng. |
| GraphQL báo không tồn tại một field | Đối chiếu schema của Backend đang chạy với query mobile. Deploy schema mới trước khi phát hành app có query mới. |
| Mở được chat và câu đơn giản chạy, còn câu tự do lỗi | Kiểm tra kết nối từ NestJS tới FastAPI, khóa dịch vụ, URL/model/key provider và thử một câu ngoài parser. |
| Đăng chuyến báo lỗi bộ diễn giải | Kiểm tra log của request `POST /internal/v1/interpret`. HTTP 401 hướng đến khóa dùng chung, 422 hướng đến hợp đồng payload hoặc lệch phiên bản, timeout hướng đến mạng hoặc provider. HTTP 200 có thể vẫn chứa `UNAVAILABLE`. |
| GitHub Actions không assume role | Đối chiếu audience và subject OIDC với trust policy của role GitHub. |
| SSM báo Failed | Lấy command ID từ Summary rồi xem output bước `deployAssistant`. Kiểm tra quyền đọc SecureString của instance role, quyền pull image và readiness. |
