# Sprint 04 · Hộp việc, đơn từ và công văn

- Hộp cá nhân tổng hợp công việc được giao, công văn đang chờ xử lý và hồ sơ cần quyết định của quản lý khác người lập. Sắp theo hạn, mục không có hạn để sau. Quyền được lọc trên máy chủ, không dựa vào ẩn giao diện.
- Thêm đơn đi công tác không kèm số tiền. Quản lý được duyệt/trả bổ sung có lý do, không tự duyệt; một đơn chỉ có một quyết định. Nếu bị trả thì lập đơn mới; vòng trình lại theo phiên bản chỉ áp dụng cho hồ sơ vật tư trong M1.
- Công văn được quản lý giao cho người cùng dự án với hạn riêng. Chỉ người được giao xác nhận đã xử lý, thao tác lặp không đổi thời điểm. Công văn không qua phê duyệt và không ghi tiền.
- Hai mẫu ChatGPT chỉ nhận loại việc/hồ sơ từ danh sách định sẵn. Không đưa trường tự do, tên, tệp, số tiền hoặc mã nội bộ vào mẫu; người dùng tự sao chép. Không gửi tự động và không gọi API.
- 14 kiểm thử tích hợp HTTP, 7 kiểm thử JavaScript, 4 kiểm thử riêng của công cụ cấu trúc FastCons đạt. Browser và khôi phục là cổng nghiệm thu S5. Không dùng dữ liệu thật.

## Demo
Đăng nhập `site-a` gửi đơn đi công tác có ngày. Đăng nhập `pm-a` xem hộp cá nhân, duyệt đơn rồi giao một công văn có hạn cho `site-a`. Quay về `site-a`, nhấn công văn trong hộp để tới mục và đánh dấu xử lý, sau đó thử hai mẫu ChatGPT và đối chiếu hộp của `site-b`. Mẫu có thể được chọn và sao chép thủ công nhưng không tự gửi qua mạng.

## Retro
Hộp cá nhân dùng một bản chụp tại thời điểm tải, chưa có thông báo realtime hoặc quy định SLA. S5 sẽ thử các vai trực tiếp trên browser desktop và viewport điện thoại, khôi phục dữ liệu và ghi biên bản GO/NO-GO.
