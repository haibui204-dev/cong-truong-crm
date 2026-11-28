# Bản sao cấu trúc FastCons cho dev

Chỉ thực hiện sau khi chủ dữ liệu duyệt một công trường và các trường được phép. Từ màn WORK, lọc đúng công trường và đúng tập việc trước khi dùng chức năng [Xuất danh sách công việc Excel](https://helpfastcons.fastwork.vn/huong-dan-module-khac/module-work/tasks/giao-dien-nguoi-dung/cach-xuat-mot-cong-viec-ve-file-excel). Không chọn toàn bộ dự án. Không cần lấy hồ sơ gốc: nếu được phép, ghi riêng loại/trạng thái tổng quát. Không gửi bảng gốc, tài khoản, danh tính nhân sự, nội dung đề xuất, URL, file đính kèm, ngày chính xác hoặc số tiền.

Điền bản CSV tối giản theo `fastcons-dev-template.csv`: đúng một dự án, tối đa 50 việc và 50 hồ sơ. Đổi người thành vai trò thử, hạn thành nhóm thời gian. Chỉ nhập mã cố định trong mẫu và danh mục sau, không thêm tên, ID gốc hay cột tự do.

- Dự án: `project,project`; trạng thái `active|planned|done`; vai `pm`.
- Công việc: `task,task`; trạng thái `todo|doing|blocked|done`; vai `pm|site|finance|director`.
- Hồ sơ: `request`; loại `purchase|payment|change|letter`; trạng thái `draft|submitted|reviewed|returned|approved|rejected`; vai là người lập giả định, chọn theo danh mục công việc. Không nhập đơn nhân sự.
- Hạn: `overdue|today|this_week|later`. Kịch bản chỉ mô phỏng khoảng hạn, không sao chép ngày gốc hoặc suy ra ngày/giờ của hồ sơ.
- Nếu trạng thái không khớp rõ ràng, không đoán. Bỏ dòng hoặc xin chốt ánh xạ. Demo không nhập khoản nợ, khoản đã trả hay bằng chứng. Mục thanh toán nhập chỉ mô phỏng trạng thái duyệt; dùng hồ sơ giả khác để thử nhập tiền.

```sh
python3 scripts/fastcons_dev_snapshot.py docs/fastcons-dev-template.csv --check-only
python3 scripts/fastcons_dev_snapshot.py docs/fastcons-dev-template.csv
```

Mở `index.html` trong thư mục tạm mà lệnh in ra. Không sync, không gửi lên Sites, GitHub hoặc ChatGPT. Dữ liệu lưu trình duyệt bằng khóa riêng cho mỗi lần sinh. Sau khi dev xong, xóa thư mục tạm và dữ liệu trình duyệt của bản dev. Công cụ chỉ tạo bản chạy cục bộ, không thay đổi FastCons, không gọi API và không sửa mã bản demo đang chạy. Bản mẫu đi kèm hoàn toàn giả lập.
