# Sprint 02 · Đề xuất mua vật tư

**Mục tiêu:** hiện trường lập đề xuất, quản lý cùng dự án duyệt hoặc trả bổ sung, mỗi bản đã trình và mỗi quyết định được lưu riêng. Chỉ dữ liệu giả trên localhost.

## Tiêu chí nghiệm thu và kết quả

| Tình huống | Kết quả |
|---|---|
| Hiện trường lập nháp; quản lý chỉ thấy sau khi gửi | Đạt qua HTTP |
| Trả bổ sung kèm lý do; người lập sửa và gửi lại | Đạt; quản lý chưa thấy nội dung đang sửa cho đến khi gửi lại |
| Đối chiếu hai bản đã trình | Đạt; giữ nguyên số tiền, nội dung, người quyết định, lý do và thời điểm; SQLite từ chối chỉnh/xóa các bản và quyết định đã lưu |
| Người lập, người không phải quản lý và người ngoài dự án không quyết định | Đạt; kiểm soát ở máy chủ |
| Hai quyết định đồng thời trên cùng bản trình | Đạt; một thành công, một nhận 409; quyết định còn sau khi mở DB lại |
| Số tiền | Chỉ nhận số nguyên dương VND; không tạo công nợ, chứng từ hoặc thanh toán |

## Demo Sprint Review

Tạo DB tạm như [Sprint 01](sprint-01.md), mở `http://127.0.0.1:8090/`. Không chia sẻ mật khẩu console hoặc tệp SQLite. Dùng `site-a` lập và gửi đề xuất 900.000 đ. Dùng `pm-a` trả bổ sung kèm lý do. Quay lại `site-a`, sửa 950.000 đ rồi gửi lại. Dùng `pm-a` duyệt kèm lý do, mở **Các bản đã trình** để đối chiếu. Dùng `site-b` kiểm tra chỉ thấy công trường B. Trong dữ liệu giả chỉ có một quản lý ở A: nếu chính `pm-a` lập, đề xuất đó không tự duyệt được vì chưa có quản lý thứ hai.

```sh
python3 -B tests/test_pilot_server.py -v
node --check pilot/ui.js
node --test tests/model.test.js
```

## Retro và backlog

- Giữ quyết định và thanh toán tách hẳn. Bước kế tiếp: quản lý ghi nhận nghĩa vụ riêng trên đúng bản được duyệt, chống ghi trùng; sau đó mới thử thanh toán từng phần.
- Trước pilot thật: nghiệm thu thao tác trên trình duyệt (đặc biệt điện thoại), chuẩn hóa vai trò người duyệt dự phòng, sao lưu/khôi phục, kiểm thử dữ liệu lớn và chốt chính sách lưu lịch sử. Không dùng sandbox này làm máy chủ production. Luồng mua vật tư chỉ là một phần WP04; chưa hỗ trợ tệp đính kèm hay duyệt nhiều cấp.
