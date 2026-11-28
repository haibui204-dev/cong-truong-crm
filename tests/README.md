# Kiểm thử M0

- `node --test tests/model.test.js`: 6 nhóm kiểm thử logic không cần thư viện bên ngoài.
- `CRM_URL=http://127.0.0.1:4173/ node tests/browser.cjs`: bản kịch bản browser tái sử dụng trên môi trường phát triển thông thường có sẵn Playwright và Chromium. Có thể đặt `CHROMIUM` là đường dẫn browser đã cài. Có thể đặt `CRM_ARTIFACTS` là thư mục ghi ảnh. Không dùng kịch bản này thay cho công cụ QA chính thức của Sites trong môi trường quản lý.
- Đã kiểm qua Chrome tại preview Sites: giao việc có phạm vi và tiêu chí, cập nhật trạng thái theo người được giao; tạo hồ sơ, trả bổ sung, gửi lại, rà soát và duyệt mô phỏng qua nhiều vai trò; nền tài chính riêng; hạn mức không vượt trong test logic; tổng tiền sau tải lại; không đưa dữ liệu gốc vào yêu cầu AI và đã sao chép thành công. Đã kiểm trang tổng quan 1363px. Chưa xác nhận Safari/iOS hay màn hẹp bằng thiết bị thật.
- Hàm ý dữ liệu: đây là bản thử dùng trình duyệt, các vai trò không xác thực. Không nhập hồ sơ, dữ liệu tài chính, hoặc tên người thật.
