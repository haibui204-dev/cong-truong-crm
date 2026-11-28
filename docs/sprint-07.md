# Sprint 07 · Hồ sơ kỹ thuật có lịch sử phiên bản

**Mục tiêu.** Từ phân loại mẫu, phát triển bốn loại: bản vẽ, kiểm tra hiện trường, nghiệm thu và bàn giao. Các loại dùng cùng vòng xét thử; không giả định ma trận duyệt, ký số hoặc nghiệm thu thật.

- Hiện trường trình với tên, loại, hạn, phạm vi, mã bản `MAU-…` và mô tả bằng chứng giả. Không nhận tệp.
- Quản lý cùng dự án, khác người lập, duyệt hoặc trả bổ sung có lý do. Hồ sơ trả bổ sung xuất hiện trong hộp việc người lập; trình lại tạo bản mới, không chỉnh bản cũ. Hồ sơ đang chờ xuất hiện trong hộp việc quản lý đủ quyền.
- Từng bản trình và quyết định được ghi riêng và không thể chỉnh/xóa qua tính năng. Ghi tranh chấp chỉ giữ một quyết định; bản cũ nhận 409. Hồ sơ kỹ thuật không tạo công nợ, chứng từ hay giao dịch.
- Thử bằng DB tạm và tài khoản giả: `site-a` trình, `pm-a` trả, `site-a` trình lại, `pm-a` duyệt, `site-b` không thấy hồ sơ. So sánh hai mã bản và hai quyết định trong lịch sử.

## Nghiệm thu
Dùng [hướng dẫn Sprint 01](sprint-01.md). `python3 -B tests/test_pilot_server.py -v` kiểm tra API, phân quyền, phiên bản, tranh chấp ghi và khôi phục. `tests/pilot_browser.py` kiểm tra thao tác desktop và viewport điện thoại qua CI. Biên bản chính thức cho SHA ứng viên nằm ở PR. Chỉ sandbox, không nhập hoặc xuất dữ liệu thật.

## Mốc tiếp theo: ba luồng còn lại
1. **Hợp đồng/dự toán:** trình bản đề xuất, rà điều khoản/phạm vi, trả sửa, duyệt một phiên bản. Không ký hợp đồng, không tự tạo nghĩa vụ.
2. **Tạm ứng:** mục đích, kỳ/mốc dự kiến, kiểm tra tài chính, duyệt và theo dõi cần đối soát. Số mẫu không sinh thực chi.
3. **Quyết toán/hóa đơn:** liên kết tham chiếu nghiệm thu và kỳ giả, khóa bản đã duyệt, tách trạng thái kiểm tra/hồ sơ hoàn thành khỏi trạng thái hạch toán. Không phát hành hóa đơn.
4. **Cổng tổng:** kiểm thử phân quyền, dữ liệu đồng thời/khôi phục, desktop/mobile viewport; báo đủ luồng nào đã làm và luồng nào chưa. Cần chốt ma trận vai thật, dữ liệu được phép và môi trường riêng trước vận hành.
