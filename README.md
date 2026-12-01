# Công Trường CRM · FastCons rebuild

Bản CRM riêng cho quản lý xây dựng, tham khảo cách tổ chức nghiệp vụ trong tài liệu công khai FastCons. Dự án độc lập với website Company59. Chỉ sử dụng dữ liệu giả; không kết nối hoặc đồng bộ FastCons.

## Phát triển song song trên nhiều hệ điều hành

Bắt đầu tác vụ mới từ ứng viên tích hợp **`integration/production-foundation-20261129`**, chứa chuỗi PR #11–14 và các sửa lỗi khôi phục giao diện đã kiểm thử. [Biên bản baseline](docs/integration-baseline-2026-11-29.md) ghi SHA nguồn, quan hệ PR và cổng CI. Nhánh này kế tiếp `dev/production-foundation` cho công việc phụ thuộc mới; các PR draft hiện có giữ nguyên nhánh và base. Mỗi máy/OS dùng clone, môi trường Python và database giả riêng; mỗi tác vụ có một người phụ trách và một nhánh. `main` hiện vẫn là M0 cũ.

- [AGENTS.md — chỉ dẫn cho người phát triển và agent](AGENTS.md)
- [Engineering directive — kiến trúc, invariant và cổng production](docs/engineering-directive.md)
- [Parallel development — Linux, macOS, Windows/WSL2, nhánh và bàn giao](docs/parallel-development.md)

QA đầy đủ hiện chạy trên Ubuntu; Windows nên dùng WSL2 cho bộ kiểm thử hiện tại. Hướng dẫn ghi rõ giới hạn native Windows và bằng chứng còn thiếu trên macOS. Nhánh chung và các PR tiếp tục ở phạm vi dữ liệu giả/draft cho đến khi có quyết định tích hợp hoặc triển khai riêng.

## Bàn giao PostgreSQL ngày 01/12/2026

Ứng viên Pilot 0.7 bổ sung tiến độ thi công, các mốc và quan hệ phụ thuộc, cùng biểu đồ so sánh với kế hoạch gốc. [Bàn giao Pilot 0.7](docs/handoff-pilot-0.7.md) · [Hướng dẫn thử tiến độ](docs/pilot-0.7.md)

Pilot 0.6 bổ sung nhập và kiểm tra BoQ theo dự án. [Bàn giao Pilot 0.6](docs/handoff-2026-12-01.md) · [Hướng dẫn thử BoQ](docs/pilot-0.6.md)

## Bản pilot hiện tại

Các nhánh sprint và nhánh audit chứa ứng dụng Python/SQLite trong **`pilot/`**. Bản này có đăng nhập thử, phân quyền dự án, giao việc, đề xuất vật tư, hồ sơ kỹ thuật/thanh toán/thương mại, đối soát và công văn. `site/` là bản M0 cũ, lưu dữ liệu trong trình duyệt; mở `site/index.html` không mở bản pilot mới.

Chạy bằng Python 3.12 với **database giả mới**:

```sh
sandbox="$(mktemp -d)"
python3 -B pilot/server.py --database "$sandbox/crm.sqlite" --port 8090
```

Mở `http://127.0.0.1:8090/`. Mật khẩu thử được in duy nhất khi khởi tạo. Tài khoản: `pm-a` (quản lý), `site-a` (hiện trường), `finance-a`, `director-a`, `archive-a` (các vai xét hồ sơ) và `site-b` (công trường khác). Không lưu database hoặc mật khẩu vào GitHub. Không dùng database cũ pre-S6 để thay thế kiểm thử khởi tạo mới.

Giao diện bắt đầu tại **Việc của tôi**. Tìm hoặc lọc theo hạn, chọn mục cần xử lý để mở đúng hồ sơ. Trên máy tính, chọn nghiệp vụ ở thanh bên; trên điện thoại, dùng **Chuyển đến**. Công trường luôn hiển thị ở thanh trên. Mỗi lần chỉ mở một nghiệp vụ. Nội dung đang soạn được giữ khi tải lại cùng công trường trong phiên; đổi công trường, đăng xuất hoặc tải lại trang sẽ xóa nội dung chưa lưu.

- [Báo cáo audit và đối chiếu UI FastCons](docs/ui-audit-2026-11-29.md)
- [Audit backend, dữ liệu và kết quả đo có giới hạn](docs/backend-production-audit-2026-11-29.md)
- [Kế hoạch production, năng lực tải và vận hành](docs/production-capacity-plan.md)
- [PROD-02: tải theo nghiệp vụ và phân trang có giới hạn](docs/performance-reads-2026-11-29.md)
- [Kế hoạch và giới hạn pilot](docs/pilot-delivery-plan.md)
- [Các luồng Sprint 08–10](docs/sprint-08-10.md)
- [Lệnh kiểm thử](tests/README.md)

Chuỗi PR đang ở trạng thái draft để review; không tự merge hoặc đưa lên production. Dữ liệu thật và triển khai vận hành cần quyết định riêng.

## Chạy bản M0 cũ

**Mở `site/index.html`** bằng Chrome hoặc Firefox trên máy tính. Không cần cài thư viện hay cung cấp khóa API. Nếu trình duyệt hạn chế lưu dữ liệu hoặc clipboard đối với tệp cục bộ, phục vụ thư mục `site` bằng máy chủ HTTP tĩnh trên địa chỉ loopback, rồi mở qua localhost. Bản Sites dùng địa chỉ riêng tư do chủ sở hữu kiểm soát.

Thử theo thứ tự:

1. Trong vai **Quản lý dự án**, vào **Công việc** và giao một việc giả cho **Kỹ sư hiện trường**. Điền phạm vi, hạn và đầu ra.
2. Đổi vai sang **Kỹ sư hiện trường**, mở hộp việc, cập nhật một việc rồi tải lại. Dữ liệu của bản thử chỉ lưu trong trình duyệt đang dùng.
3. Trình một hồ sơ giả, đổi vai để rà soát và trả bổ sung; sửa và trình lại; dùng người duyệt khác để quyết định. Với đề nghị thanh toán, xem riêng mục đã duyệt, đối chiếu phải trả và thực chi mẫu.
4. Trong mục ChatGPT, xem trước một bản PLAN/REVIEW, sao chép khi phù hợp. Bản thử không tự gửi dữ liệu hoặc thi hành câu trả lời.

## Tài liệu

- [Phạm vi, nghiên cứu và nghiệm thu](docs/product-scope.md): so sánh tài liệu FastCons, 7 gói việc, phân vai và các cổng M0–M2.
- [Kiến trúc và kế hoạch triển khai](docs/architecture-and-delivery.md): lõi dữ liệu, điều kiện pilot, phân quyền, cách dùng ChatGPT.
- [Backlog phân công CSV](docs/backlog.csv): phạm vi, điều kiện nghiệm thu và phụ thuộc theo từng việc.
- `tests/`: kiểm thử logic chạy bằng `node --test tests/model.test.js`, không cần cài thư viện npm. Bộ kịch bản trình duyệt tùy chọn ở `tests/browser.cjs`; chạy trên một môi trường kiểm thử với Playwright/Chromium riêng, đặt `CRM_URL` trỏ đúng bản thử. Không chạy với FastCons hay Production.

## Giới hạn của các bản thử

Trong M0, nút đổi vai chỉ minh họa và không có đăng nhập hoặc phân quyền máy chủ. Bản pilot có đăng nhập và phân quyền dự án trên máy chủ cục bộ, lưu lịch sử và kiểm thử khôi phục SQLite. Cả hai chỉ dùng dữ liệu giả, chưa có đồng bộ thật, upload chứng từ, sổ cái hay chuyển tiền. SSO, môi trường HTTPS, quản lý phiên/tài khoản vận hành, tệp riêng và quy trình nâng cấp database cần hoàn thiện trước pilot dữ liệu thật. Qua kiểm thử sandbox không đồng nghĩa đủ điều kiện triển khai ngoài công trường.
