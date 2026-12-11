# Công Trường CRM

Bản thử CRM riêng cho quản lý xây dựng, tham khảo tài liệu công khai FastCons. Toàn bộ dữ liệu ban đầu là dữ liệu giả. Dự án độc lập với website Company59 và phiên theo dõi FastCons hiện tại.

## Chạy thử bản M0 (demo tĩnh)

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

## Bản pilot PostgreSQL (nhà phát triển)

`foundation/` là bản pilot riêng trên PostgreSQL cho dữ liệu giả, tách khỏi bản M0 trong `site/`. Xem [thiết lập PostgreSQL](docs/postgres-setup.md), [Pilot 0.4](docs/pilot-0.4.md) và [Pilot 0.5](docs/pilot-0.5.md). Bản này cũng chỉ dùng dữ liệu giả và chưa phải hệ thống vận hành.

## Chưa dùng cho vận hành thật

- `site/`: demo tĩnh; nút đổi vai chỉ minh họa, không có đăng nhập hay phân quyền máy chủ.
- `pilot/`: API SQLite chạy loopback để kiểm thử dữ liệu giả, không phục vụ tài nguyên tĩnh.
- `foundation/`: pilot PostgreSQL có đăng nhập và phạm vi dự án trong sandbox; không phải hệ thống thanh toán hay môi trường production.

Không nhập dữ liệu thật vào các bản thử. Xem [ma trận kiểm thử](tests/README.md) và [báo cáo rà soát hiện tại](docs/qa-review-2026-12-11.md) để biết phần nào đã kiểm chứng và phần nào còn thiếu.
