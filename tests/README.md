# Kiểm thử Công Trường CRM

## Pilot Python/SQLite và UI

Từ thư mục gốc checkout, dùng Python 3.12 và Node:

```sh
python3 -B tests/test_pilot_server.py -v
python3 -B tests/test_payment_flow.py -v
node --test tests/*.test.js
node --check pilot/ui.js
```

Các bài HTTP tạo database giả riêng, kiểm tra phân quyền, lịch sử bất biến, ghi đồng thời, đối soát, khôi phục và vòng trình/trả/trình lại của đề xuất trong hộp việc.

Kiểm thử trình duyệt cần Playwright và Chromium (CI cài trong môi trường tạm riêng):

```sh
python3 -B tests/pilot_browser.py
python3 -B tests/pilot_ui_regressions.py
```

`pilot_browser.py` đi qua toàn bộ luồng nghiệp vụ. `pilot_ui_regressions.py` kiểm tra điều hướng từng nghiệp vụ, lọc theo ngày Việt Nam, tìm kiếm không dấu, giữ bản soạn trong cùng công trường, xóa bản soạn khi đổi công trường/đăng xuất, khôi phục sau lỗi tải, hết phiên và phản hồi đến chậm. Hai bộ chạy Chromium desktop 1440×900 và viewport điện thoại 390×844. Đây không phải kiểm thử Safari hoặc thiết bị iPhone thật.

Có thể đặt `CRM_CHROMIUM` thành đường dẫn Chromium đã cài. Đặt `CRM_SCREENSHOTS` thành thư mục tạm để lưu ảnh giao diện giả từ bộ hồi quy; CI đính kèm ảnh trong artifact `crm-ui-screenshots`. Không đưa dữ liệu hay mật khẩu thật vào kiểm thử. Nếu chưa có browser hoặc không tải được, ghi chưa xác minh; kiểm tra cú pháp không thay thế kết quả browser.

## Audit backend và đo tải có giới hạn

Hai hồi quy mới kiểm tra request thương mại chưa nhận đủ body không giữ khóa ghi SQLite, và JSON có Unicode không hợp lệ trả 400 nhưng tiếng Việt/emoji hợp lệ vẫn được lưu. Các kiểm thử này nằm trong `tests/test_pilot_server.py`.

[Các probe hiệu năng](performance/README.md) dùng dữ liệu giả mới, loopback và giới hạn nhỏ để đo tăng trưởng truy vấn/dung lượng, đuôi độ trễ kết nối và tính chính xác số nguyên. Không dùng kết quả này làm cam kết số người dùng production; cổng kiểm thử production nằm trong [kế hoạch năng lực tải](../docs/production-capacity-plan.md). CI kiểm thử chức năng cho PR vào cả nhánh `sprint/**` và `audit/**`; không dùng microbenchmark làm ngưỡng throughput CI.

## M0 cũ

- `node --test tests/model.test.js`: 6 nhóm kiểm thử logic không cần thư viện bên ngoài.
- `CRM_URL=http://127.0.0.1:4173/ node tests/browser.cjs`: bản kịch bản browser tái sử dụng trên môi trường phát triển thông thường có sẵn Playwright và Chromium. Có thể đặt `CHROMIUM` là đường dẫn browser đã cài. Có thể đặt `CRM_ARTIFACTS` là thư mục ghi ảnh. Không dùng kịch bản này thay cho công cụ QA chính thức của Sites trong môi trường quản lý.
- Đã kiểm qua Chrome tại preview Sites: giao việc có phạm vi và tiêu chí, cập nhật trạng thái theo người được giao; tạo hồ sơ, trả bổ sung, gửi lại, rà soát và duyệt mô phỏng qua nhiều vai trò; nền tài chính riêng; hạn mức không vượt trong test logic; tổng tiền sau tải lại; không đưa dữ liệu gốc vào yêu cầu AI và đã sao chép thành công. Đã kiểm trang tổng quan 1363px. Chưa xác nhận Safari/iOS hay màn hẹp bằng thiết bị thật.
- Hàm ý dữ liệu: đây là bản thử dùng trình duyệt, các vai trò không xác thực. Không nhập hồ sơ, dữ liệu tài chính, hoặc tên người thật.
