# Sprint 08–10 · Ba luồng xét hồ sơ nội bộ

- **Hợp đồng/dự toán:** người lập gửi bản đề xuất với mã gốc giả không đổi; quản lý khác người lập có thể trả kèm lý do. Trình lại tạo bản mới và giữ bản trước. “Đã duyệt nội bộ” không thay hợp đồng gốc, không phải ký kết hoặc phát sinh nghĩa vụ.
- **Tạm ứng:** mục đích, giá trị nguyên dương và kỳ/mốc giả. Tài chính kiểm tra → người duyệt khác xét nội bộ → người khác xác nhận đã đối soát hồ sơ. “Cần đối soát” không chứng minh tiền đã giải ngân; xác nhận không tạo chứng từ hay bút toán.
- **Quyết toán/hóa đơn:** chọn bản nghiệm thu đã duyệt đúng dự án (cả máy chủ kiểm tra), lưu số phiên bản và mã kỳ. Có thể lưu cả mã hóa đơn gốc và mã thay thế trong một hồ sơ; giá trị đang xét là của tài liệu thay thế nếu có, không cộng cả hai. Đây là mô phỏng xét chứng cứ, không xác nhận tính pháp lý của chứng từ, hạch toán, phát hành hóa đơn hay khuyến nghị thuế.
- Lịch sử phiên bản/quyết định chỉ ghi thêm. Hồ sơ trả bổ sung quay lại hộp việc của người lập; người xử lý tiếp theo theo đúng vai trò và khác người đã xử lý bản đó (trừ lượt trình của người lập). Đọc chéo dự án bị chặn; ghi tranh chấp trên cùng bản chỉ một thao tác thành công. Quyền đọc dành cho tác giả và vai trò xử lý cùng dự án.

## Nghiệm thu và giới hạn

Khởi tạo **SQLite mới với dữ liệu giả**, theo [hướng dẫn sandbox](sprint-01.md); giữ các snapshot cũ riêng. Không thử nâng cấp hoặc mang tài khoản từ một database pre-S6. Chạy bộ HTTP, luật thanh toán, JavaScript và browser desktop/mô phỏng điện thoại theo CI. Bài HTTP tạo bản nghiệm thu v1 bị trả rồi v2 được duyệt, từ chối v1 và hồ sơ dự án khác; hoàn thành quyết toán với hóa đơn thay thế 900 thay vì hóa đơn gốc 1.000, mở lại dữ liệu sau backup và xác nhận không đổi công nợ/thực chi. Browser dùng cùng chuỗi với nghiệm thu kỹ thuật và ba hồ sơ nội bộ. Không mô phỏng offset hay thiết bị Safari thật.

Luồng này chỉ dành cho sandbox và chưa đủ để triển khai production. Trước khi dùng thật cần xác nhận lại vai trò, quy định hồ sơ gốc, kế toán, lưu chứng từ, phân quyền, dữ liệu và môi trường vận hành. Không kết nối FastCons/API thanh toán.
