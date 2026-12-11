# Kiểm thử Công Trường CRM

## PostgreSQL và tài khoản runtime riêng

Các bộ dưới đây cần PostgreSQL 17 dùng riêng cho dữ liệu giả. Đặt
`CRM_TEST_ADMIN_DSN` thành DSN quản trị của một database có thể hủy; không dùng
database hay tài khoản production. Bộ fixture tạo schema riêng cùng hai tài khoản
LOGIN ngẫu nhiên: tài khoản migration sở hữu schema, tài khoản runtime không sở
hữu đối tượng, không có thành viên role khác và chỉ nhận quyền ứng dụng cần
thiết. Mật khẩu sinh trong bộ nhớ, không ghi ra repo hoặc log. Cách dựng database
và chạy preview thủ công ở [hướng dẫn PostgreSQL](../docs/postgres-setup.md).

```sh
export CRM_TEST_ADMIN_DSN='postgresql://<admin>:<password>@127.0.0.1:5432/crm_test'
python3 -B -m unittest discover -s tests -p test_postgres_material_requests.py -v
python3 -B -m unittest discover -s tests -p test_postgres_runtime_roles.py -v
python3 -B -m unittest discover -s tests -p test_postgres_browser_app.py -v
python3 -B -m unittest discover -s tests -p test_postgres_processes.py -v
python3 -B -m unittest discover -s tests -p test_postgres_dossiers.py -v
python3 -B -m unittest discover -s tests -p test_postgres_project_files.py -v
python3 -B -m unittest discover -s tests -p test_postgres_tasks.py -v
python3 -m pytest -q tests/test_postgres_migrations.py tests/test_postgres_boq.py tests/test_postgres_schedule.py tests/test_postgres_diary.py tests/test_postgres_quantities.py tests/test_postgres_progress.py tests/test_postgres_counterparties.py tests/test_postgres_supply.py tests/test_postgres_stock.py tests/test_postgres_attendance.py
python3 -B -m unittest discover -s tests -p test_postgres_pool_503.py -v
python3 -B -m unittest discover -s tests -p test_pilot_assets.py -v
```

- `test_postgres_migrations.py`: chạy migration thật 001–015 trên schema sạch và
  nâng cấp từ bộ Slice A 001–007, giữ nguyên hash các migration đã áp dụng.
- `test_postgres_supply.py`: định mức vật tư theo dòng BoQ (định mức 5, đã thi
  công 6 → gắn cờ vượt định mức, không tự cắt; sửa định mức giữ lịch sử) và đơn
  mua của nhà cung cấp (phát hành đơn số lượng 10 hiển thị còn lại 10.000 trước
  khi nhận hàng, nhận 4 → còn 6, hủy đơn, replay khóa lệnh, 409 khi phiên bản
  cũ, từ chối truy cập chéo dự án và phân trang có cursor).
- `test_postgres_stock.py`: giao nhận và kho công trường — đơn 10 nhận 6 + 4
  (còn lại 0, chặn nhận vượt), xuất 7 rồi trả 2 → tồn cuối 5 đúng đơn vị; replay
  biên nhận cùng khóa, 409 khi payload đổi; luân chuyển giữa hai kho giữ tổng dự
  án, đảo một phần tham chiếu đúng bút toán gốc; bất biến `tồn đầu + phát sinh =
  tồn cuối` theo từng kho, trigger chặn sửa lịch sử/sai số dư, từ chối truy cập
  chéo dự án và phân trang cursor theo view.
- `test_postgres_attendance.py`: chấm công hiện trường — ghi hai thành viên
  trong một tổ/ngày, trùng tổ/ngày/thành viên bị từ chối 409 và không sinh dòng
  thứ hai, sửa công kèm lý do giữ nguyên bản gốc và tổng chỉ tính bản hiệu lực,
  24,5 giờ bị từ chối, trần 24 giờ/người/ngày, ngày công tương lai hoặc ngày
  không hợp lệ bị từ chối, từ chối truy cập chéo dự án, migration 015 và phân
  trang theo khoảng ngày có cursor.
- `test_postgres_counterparties.py`: đối tác theo dự án (một nhà cung cấp và một
  nhà thầu phụ; cùng một tổ chức đổi vai trò ở dự án khác) và hợp đồng chủ đầu
  tư/giao khoán với dòng ghim đúng phiên bản BoQ, hạng mục và đơn vị; sửa dòng
  tạo phiên bản mới giữ nguyên khối lượng/đơn giá cũ, lệch đơn vị hoặc ghim BoQ
  bị từ chối ở cả miền lẫn trigger, đọc có cursor và từ chối truy cập chéo dự án.
- `test_postgres_quantities.py`: khối lượng đã thi công gắn bản nhật ký và dòng
  BoQ đã ghim; tổng 4.00 + 3.50 = 7.50, sửa 4.00 → 3.00 còn 6.50 với lịch sử
  duyệt cũ; replay cùng khóa, 409 khi phiên bản cũ, đơn vị lệch bị giữ, cô lập
  dự án/tenant và hai kết nối độc lập tranh nhau một người thắng.
- `test_postgres_progress.py`: so sánh kế hoạch và thực tế theo hạng mục — ngày
  nhật ký đã duyệt so với ngày tiến độ, khối lượng đã phát hành so với dòng BoQ
  (nhãn `% khối lượng BoQ line`, `no_data` rõ ràng thay vì 0 hay 100%), cờ chậm
  với mã lý do, mốc quá hạn, cô lập dự án và phân trang có cursor.

- `test_postgres_material_requests.py`: miền đề nghị mua vật tư, phiên bản bất
  biến, quyết định trùng và ghi đồng thời.
- `test_postgres_runtime_roles.py`: quyền runtime bị từ chối tại PostgreSQL, giả
  tài khoản bằng `SET ROLE`, bảng tạm giả quyền, thứ tự khóa và nâng cấp schema
  có dữ liệu từ các migration trước.
- `test_postgres_browser_app.py`: luồng HTTP/trình duyệt trên runtime thật, phiên
  đăng nhập, phân quyền theo dự án và các đường đọc/ghi.
- `test_postgres_processes.py`: hai tiến trình loopback độc lập, khóa membership
  và thu hồi phiên.
- `test_postgres_dossiers.py`: trình, trả bổ sung, trình lại, duyệt hồ sơ kỹ
  thuật; lịch sử theo phiên bản và quyết định cạnh tranh.
- `test_postgres_project_files.py`: tệp riêng tư gắn với revision, giới hạn
  loại/kích thước, tải xuống sau thu hồi quyền, hạn mức theo dự án.
- `test_postgres_tasks.py`: giao việc, lịch sử theo phiên bản, biên nhận không
  đổi trạng thái và giới hạn trang.
- `test_postgres_pool_503.py`: cạn pool trả JSON 503, không lẫn với 429.
- `test_pilot_assets.py`: hợp đồng API-only của pilot SQLite; không phục vụ
  HTML/JS/CSS tĩnh.

`test_postgres_recovery.py` cần hai cụm PostgreSQL 17 và `docker exec`, nên chạy
trong workflow riêng
[`postgres-recovery.yml`](../.github/workflows/postgres-recovery.yml).

Trình duyệt dùng Chromium cài trong CI. Bộ đầy đủ hiện có bằng chứng trên Ubuntu;
các kiểm thử quyền tệp dùng POSIX `0600`, nên native Windows chưa được xác nhận —
dùng WSL2 với dữ liệu trong filesystem Linux cho bộ hiện tại. Khi thiếu database,
dùng bằng chứng CI của đúng commit và ghi rõ môi trường đã kiểm chứng.

## Pilot SQLite API (loopback, dữ liệu giả)

Hai bộ dưới đây không cần PostgreSQL: mỗi kiểm thử tự tạo database SQLite tạm và
server loopback trong `pilot/`. Workflow `pilot-sqlite-api.yml` chạy chúng cho
pull request vào `main`:

```sh
python3 -B -m unittest discover -s tests -p test_payment_flow.py -v
python3 -B -m unittest discover -s tests -p test_pilot_server.py -v
python3 -B -m unittest discover -s tests -p test_pilot_reads.py -v
```

- `test_payment_flow.py`: chính sách thuần cho hồ sơ thanh toán nhiều vai trò —
  duyệt và hoàn thành là hai bước khác nhau, đúng vai trò, không tự duyệt/tái dùng
  người xử lý, trạng thái cuối cùng là kết thúc.
- `test_pilot_server.py`: đăng nhập/phiên, phạm vi thành viên và nhật ký, đề xuất
  vật tư, tài chính, công tác/công văn, hộp việc, hồ sơ thanh toán, hồ sơ kỹ thuật
  theo phiên bản, hồ sơ thương mại (hợp đồng/tạm ứng/quyết toán), sao lưu SQLite
  tổng hợp và fixture intake chỉ nhận dữ liệu mẫu qua HTTP.
- `test_pilot_reads.py`: phân trang/cursor, tìm kiếm Unicode và số lượng truy vấn
  có giới hạn trên các trang đọc.

`pilot/backup.py` (sao lưu tổng hợp: `verify`, `copy_database`, xóa phiên cũ) và
`pilot/intake_fixture.py` (fixture mới chỉ nhận hai cột mã mẫu) chỉ dùng dữ liệu
giả; đây không phải công cụ sao lưu vận hành. Trên native Windows `os.open`
không giữ quyền `0600` (báo `0666`); kiểm tra quyền tệp chỉ chạy trên POSIX và
CI Ubuntu là bằng chứng cho phần đó.

## M0 cũ

- `node --test tests/model.test.js`: 6 nhóm kiểm thử logic không cần thư viện bên ngoài.
- `CRM_URL=http://127.0.0.1:4173/ node tests/browser.cjs`: bản kịch bản browser tái sử dụng trên môi trường phát triển thông thường có sẵn Playwright và Chromium. Có thể đặt `CHROMIUM` là đường dẫn browser đã cài. Có thể đặt `CRM_ARTIFACTS` là thư mục ghi ảnh. Không dùng kịch bản này thay cho công cụ QA chính thức của Sites trong môi trường quản lý.
- Đã kiểm qua Chrome tại preview Sites: giao việc có phạm vi và tiêu chí, cập nhật trạng thái theo người được giao; tạo hồ sơ, trả bổ sung, gửi lại, rà soát và duyệt mô phỏng qua nhiều vai trò; nền tài chính riêng; hạn mức không vượt trong test logic; tổng tiền sau tải lại; không đưa dữ liệu gốc vào yêu cầu AI và đã sao chép thành công. Đã kiểm trang tổng quan 1363px. Chưa xác nhận Safari/iOS hay màn hẹp bằng thiết bị thật.
- Hàm ý dữ liệu: đây là bản thử dùng trình duyệt, các vai trò không xác thực. Không nhập hồ sơ, dữ liệu tài chính, hoặc tên người thật.
