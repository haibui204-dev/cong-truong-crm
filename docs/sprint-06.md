# Sprint 06 · Luồng hồ sơ thanh toán nhiều bước

**Mục tiêu:** dùng bài học từ một công trường tham chiếu để phát triển hồ sơ thanh toán nhiều vai. Dữ liệu đi qua tính năng là dữ liệu tự tạo, không liên kết bản ghi thật. Bộ nạp ở S5 chỉ giúp đối chiếu phạm vi mẫu, không tạo hồ sơ điều hành.

1. Hiện trường trình với mã hóa đơn và mã kỳ dạng `MAU-…`, hạn và tiêu đề.
2. Người rà kỹ thuật xác nhận để chuyển cho tài chính.
3. Người rà tài chính xác nhận để chuyển người duyệt cuối.
4. Người duyệt cuối có thể duyệt hoặc từ chối, có lý do. **Đã phê duyệt** vẫn chưa **Hoàn thành**.
5. Người ghi hoàn thành xác nhận riêng. Không tự ghi công nợ, thanh toán hoặc thực chi.

Mỗi bước có quyền đúng dự án, một người không xử lý hai bước trên cùng hồ sơ, người lập không tự xét, và cả lịch sử lẫn phiên bản đều ghi cùng giao dịch. Hai lần ghi cùng phiên bản chỉ giữ một. Trả bổ sung kết thúc bản hiện tại, chưa hỗ trợ phả hệ bản trình cho luồng này. Hủy chỉ do người lập trước khi có người xử lý. Số vai trò và phê duyệt thật chưa được xác nhận, không dùng như quy trình chính thức của doanh nghiệp.

## Demo và kiểm thử

Khởi tạo DB mới bằng [hướng dẫn Sprint 01](sprint-01.md). Tài khoản mẫu: `site-a` trình, `pm-a` kỹ thuật, `finance-a` tài chính, `director-a` duyệt, `archive-a` xác nhận, `site-b` không có quyền đọc. Dùng mã hóa đơn `MAU-HD-01` và mã kỳ `MAU-KY-01`. Không nhập số hóa đơn/khách hàng thật.

- HTTP 17/17, quy tắc luồng 3/3, kiểm thử JavaScript 7/7, kiểm tra cú pháp đạt cục bộ.
- Kiểm thử browser tự động gồm bốn bước và hộp việc theo vai. Kết quả chỉ được coi đạt sau khi CI trên đúng commit chạy thành công.
- Cổng chuyển sang pilot thật: chốt ma trận vai, lưu bằng chứng, quy tắc ký duyệt, luồng từ chối/trình lại, cách đối chiếu chứng từ và giới hạn bảo mật. Việc duyệt hồ sơ không chứng minh tiền đã chi.
