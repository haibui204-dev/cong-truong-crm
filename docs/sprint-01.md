# Sprint 01 · Giao việc có phân quyền

**Mục tiêu:** chứng minh hai người dùng có thể giao và cập nhật cùng một công việc qua máy chủ; người ngoài dự án không thấy dữ liệu; thay đổi được lưu và có lịch sử. Bản demo M0 đã host không đổi. Sprint này là lát cắt cục bộ của WP02 và WP03, chưa hoàn thành toàn bộ M1.

## Review

- Có ba tài khoản giả ở hai công trường, mật khẩu ngẫu nhiên được sinh trên máy chạy. Phiên đăng nhập được kiểm tra trên máy chủ. PM công trường A giao việc cho thành viên A với hạn, phạm vi và tiêu chí hoàn thành. Hiện trường A cập nhật việc được giao.
- API kiểm tra quyền theo công trường ngay cả với URL trực tiếp. Thành viên B không đọc hoặc sửa việc A. PM mới mở lại việc đã hoàn tất. Lịch sử gồm người thực hiện, phiên bản, thời điểm và trạng thái trước/sau.
- Hai lần cập nhật cạnh tranh trên cùng phiên bản: một thành công, một nhận 409 để tải lại. Lịch sử và trạng thái kiểm tra lại từ một máy chủ khác dùng cùng tệp SQLite.
- Kiểm thử tích hợp HTTP cục bộ có đăng nhập/đăng xuất, phạm vi, lưu dữ liệu và lịch sử, ghi đồng thời, đầu vào và tải tài nguyên giao diện. Chưa có kiểm thử thao tác giao diện bằng trình duyệt cho Sprint 1 hoặc trên iPhone. Không dùng dữ liệu FastCons.

## Cách tự chạy

Python 3.12, không cần thư viện ngoài. Trên bản checkout, tạo thư mục tạm riêng hoặc dùng `mktemp -d`, rồi chạy:

```sh
sandbox="$(mktemp -d)"
python3 -B pilot/server.py --database "$sandbox/sprint-01.sqlite" --port 8090
```

Mở `http://127.0.0.1:8090/`. Console chỉ in mật khẩu giả lần tạo tệp mới. Đăng nhập `pm-a`, giao việc cho `site-a`; đăng xuất và đổi tài khoản để cập nhật. Đăng nhập `site-b` để xác nhận chỉ thấy công trường B. Dừng tiến trình và xóa thư mục tạm khi xong. Không đưa tệp SQLite hoặc mật khẩu vào GitHub.

```sh
python3 -B tests/test_pilot_server.py -v
node --test tests/model.test.js
```

## Retro và vòng kế tiếp

- Giữ lát cắt nhỏ để xác minh quyền và lưu lịch sử trước khi nối luồng phê duyệt. SQLite + máy chủ loopback phù hợp kiểm thử nhanh, không phải kiến trúc production: còn thiếu SSO, HTTPS, chống thử mật khẩu, PostgreSQL và sao lưu/khôi phục đã thử.
- **Tiếp theo: WP04, đề xuất mua vật tư.** Người lập → bản trình bất biến → một người khác rà soát/duyệt hoặc trả bổ sung. Chặn tự duyệt, sai dự án, quyết định trùng. Phê duyệt không tạo công nợ hoặc thực chi. Bổ sung kịch bản kiểm thử UI quản lý/hiện trường và chốt tiêu chí khôi phục trước pilot.
- Clone FastCons là nhánh riêng, chưa lấy dữ liệu thật và không chặn các sprint dùng dữ liệu giả. Chỉ dùng công trường/trường dữ liệu được xác nhận riêng.
