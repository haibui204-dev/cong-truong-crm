# Nghiệm thu ứng viên M1 · Dữ liệu giả

**Trạng thái hiện tại: CHƯA GO.** Chạy được server và khôi phục trên localhost; cần kết quả browser full-flow desktop và mobile viewport từ bản ứng viên. Không đưa ra production hoặc nhập dữ liệu thật.

| Tiêu chí | Bằng chứng |
|---|---|
| Tách quyền dự án, vai trò, URL trực tiếp, quyết định/cập nhật cạnh tranh | Đạt trong bộ 16 kiểm thử tích hợp HTTP |
| Tách duyệt, nghĩa vụ, thực chi; từ 900.000 đ → còn 500.000 đ → 0 đ | Đạt; mã chứng từ, số tiền và quyền được kiểm tra trong cùng giao dịch |
| Đơn không tài chính, công văn, hộp việc và mẫu ChatGPT | Đạt logic/HTTP; không có luồng gửi tự động |
| Khôi phục độc lập | Đạt; khôi phục số dư 500.000 đ tại thời điểm sao lưu, lịch sử và quyền còn nguyên; phiên cũ mất hiệu lực; không ghi đè |
| Desktop + mobile viewport | Có kịch bản `tests/pilot_browser.py`; chưa có kết quả đạt ở môi trường hiện tại. Không truy cập loopback từ trình duyệt cloud và môi trường không tải được gói browser cục bộ. Chạy lại với GitHub Actions trên PR riêng hoặc Chromium được cài tương thích. |

## Chạy và tái hiện
Dùng Python 3.12 và [hướng dẫn Sprint 01](sprint-01.md). Chỉ làm trong thư mục quyền riêng, với SQLite dữ liệu giả; không dùng dữ liệu thực tế. Sao lưu trực tuyến qua SQLite Backup API và diễn tập phục hồi sang tên mới:

```sh
umask 077
python3 -B pilot/backup.py "$sandbox/pilot.sqlite" "$sandbox/snapshot.sqlite"
python3 -B pilot/backup.py "$sandbox/snapshot.sqlite" "$sandbox/restored.sqlite"
python3 -B pilot/server.py --database "$sandbox/restored.sqlite" --port 8091
```

Đăng nhập lại bằng tài khoản giả ban đầu; đối chiếu số dư và audit, rồi dừng máy chủ. Xóa các bản tạm. Không đưa SQLite, mẫu nội bộ hoặc mật khẩu lên GitHub, log CI hay Sites. Backup CLI kiểm tra toàn vẹn và khóa ngoại, không cho ghi đè, loại bỏ phiên đăng nhập.

```sh
python3 -B tests/test_pilot_server.py -v
node --test tests/model.test.js tests/pilot_planning.test.js
python3 -m playwright install chromium --only-shell
python3 -B tests/pilot_browser.py
```

Có thể đặt `CRM_CHROMIUM` thành đường dẫn Chromium đã cài. Kiểm thử browser tự sinh tài khoản và DB mẫu cho mỗi kích thước, chỉ dùng localhost và không lưu trace chứa mật khẩu. Khi đạt, ghi lại SHA và kết quả; viewport không thay thế thiết bị thật.

## Mẫu tham chiếu quy trình dự án

Mã nguồn có bộ nạp hai cột allowlist `kind,observed_state` vào DB mới theo dự án giả riêng. Không tải lên mẫu lấy từ công cụ nguồn. Năm loại tổng quát: thanh quyết toán/hóa đơn, hợp đồng/dự toán, kỹ thuật, tạm ứng và thanh toán. Giữ `approved` và `completed` khác nhau; trạng thái nguồn chỉ để quan sát, không tạo hồ sơ nghiệp vụ, công nợ hoặc chứng từ. Định danh người, bình luận, ngày, tiền, tệp, ID và URL không thuộc lược đồ.

Sprint tham chiếu tiếp theo: luồng thanh toán mẫu nhiều bước, tách kỹ thuật/QL dự án, kiểm tra tài chính và duyệt, sau đó xác nhận hoàn thành; nhật ký không đổi, không tự duyệt/nhảy bước. Gắn tham chiếu hóa đơn và kỳ bằng mã giả; đối soát là bước riêng, không tự tạo tiền hoặc coi trạng thái “Hoàn thành” là đã trả. Chuỗi chính xác của doanh nghiệp cần xác nhận riêng, không suy ra mọi hồ sơ có cùng số bước.
