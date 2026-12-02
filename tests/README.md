# Kiểm thử Công Trường CRM

## Môi trường và phát triển nhiều OS

Xem [hướng dẫn phát triển song song](../docs/parallel-development.md) cho clone/venv/database riêng, lệnh Bash/PowerShell và bằng chứng theo OS. QA đầy đủ hiện có trên Ubuntu. Kiểm thử quyền backup dùng POSIX `0600`; native Windows cần chính sách/quyền ACL tương đương và chưa được xác nhận. Dùng WSL2 với dữ liệu trong filesystem Linux cho bộ hiện tại. Các probe có `SIGALRM` không chạy như lệnh native Windows. Không bỏ kiểm thử quyền để gọi kết quả là đầy đủ.

## Pilot Python/SQLite và UI

Từ thư mục gốc checkout, dùng Python 3.12 và Node có test runner tích hợp. Các lệnh dưới đây là POSIX; dùng interpreter của venv như hướng dẫn và đặt `PYTHONUTF8=1` cho cả subprocess. CI ghi phiên bản Python/SQLite/Node thực tế; Node chưa được pin thành hợp đồng runtime production:

```sh
python3 -B tests/test_pilot_server.py -v
python3 -B tests/test_pilot_reads.py -v
python3 -B tests/test_payment_flow.py -v
node --test tests/model.test.js tests/pilot_planning.test.js
node --check pilot/ui.js
```

Các bài HTTP tạo database giả riêng, kiểm tra phân quyền, lịch sử bất biến, ghi đồng thời, đối soát, khôi phục và vòng trình/trả/trình lại của đề xuất trong hộp việc.

`test_pilot_reads.py` dùng database riêng cho các trang dữ liệu lớn: giới hạn trang, cursor gắn với tài khoản/phạm vi/bộ lọc, quyền sau thu hồi, tìm kiếm không dấu, tổng hộp việc trên mọi trang, lịch sử phân trang và số dư tính từ toàn bộ chứng từ. Bộ này so sánh số câu SELECT ở 100 và 1.000 bản ghi; không dùng thời gian chạy làm cam kết năng lực production.

Kiểm thử trình duyệt cần Playwright và Chromium (CI cài trong môi trường tạm riêng):

```sh
python3 -B tests/pilot_browser.py
python3 -B tests/pilot_ui_regressions.py
```

`pilot_browser.py` đi qua toàn bộ luồng nghiệp vụ. `pilot_ui_regressions.py` kiểm tra điều hướng từng nghiệp vụ, lọc theo ngày Việt Nam, tìm kiếm không dấu, giữ bản soạn trong cùng công trường, xóa bản soạn khi đổi công trường/đăng xuất, khôi phục sau lỗi tải, hết phiên và phản hồi đến chậm. Hai bộ chạy Chromium desktop 1440×900 và viewport điện thoại 390×844. Đây không phải kiểm thử Safari hoặc thiết bị iPhone thật.

Các hồi quy tải từng nghiệp vụ kiểm tra số request, trang trước/sau, mở hồ sơ ngoài trang đầu trực tiếp từ hộp việc, giữ bản soạn qua đổi trang, tìm lựa chọn ngoài trang đầu và tải chứng từ theo yêu cầu. GET cũ có thể bị hủy khi đổi màn hình; PATCH đã gửi vẫn phải hoàn thành và được đọc lại đúng.

Có thể đặt `CRM_CHROMIUM` thành đường dẫn Chromium đã cài. Đặt `CRM_SCREENSHOTS` thành thư mục tạm để lưu ảnh giao diện giả và ảnh tại bước lỗi của cả hai bộ browser; CI đính kèm ảnh trong artifact `crm-ui-screenshots`. Không lưu trace chứa thông tin đăng nhập. Không đưa dữ liệu hay mật khẩu thật vào kiểm thử. Nếu chưa có browser hoặc không tải được, ghi chưa xác minh; kiểm tra cú pháp không thay thế kết quả browser.

## Audit backend và đo tải có giới hạn

Hai hồi quy mới kiểm tra request thương mại chưa nhận đủ body không giữ khóa ghi SQLite, và JSON có Unicode không hợp lệ trả 400 nhưng tiếng Việt/emoji hợp lệ vẫn được lưu. Các kiểm thử này nằm trong `tests/test_pilot_server.py`.

[Các probe hiệu năng](performance/README.md) dùng dữ liệu giả mới, loopback và giới hạn nhỏ để đo tăng trưởng truy vấn/dung lượng, đuôi độ trễ kết nối và tính chính xác số nguyên. Không dùng kết quả này làm cam kết số người dùng production; cổng kiểm thử production nằm trong [kế hoạch năng lực tải](../docs/production-capacity-plan.md). CI kiểm thử chức năng cho PR vào `main`, `sprint/**`, `audit/**`, `perf/**`, `dev/production-foundation` và ứng viên chung `integration/production-foundation-20261129`; không dùng microbenchmark làm ngưỡng throughput CI.

## PostgreSQL và tài khoản runtime riêng

Các bộ dưới đây cần PostgreSQL 17 dùng riêng cho dữ liệu giả. Đặt `CRM_TEST_ADMIN_DSN` thành DSN quản trị của database có thể hủy; không dùng database hay tài khoản production. Bộ fixture tạo tên ngẫu nhiên cho hai tài khoản LOGIN không có superuser và một schema riêng: tài khoản migration sở hữu schema, tài khoản runtime không sở hữu đối tượng, không có thành viên role khác và chỉ nhận quyền ứng dụng cần thiết. Mật khẩu sinh trong bộ nhớ, không ghi ra repo hoặc log.

Quyền quản trị chỉ dùng tạo/dọn fixture và kiểm tra các cấu hình quyền sai. Migration, dữ liệu mẫu, thu hồi quyền và fault injection dùng kết nối owner riêng. Tất cả lệnh nghiệp vụ, các cuộc đua ghi và HTTP/trình duyệt dùng thông tin đăng nhập runtime thực; không chạy ứng dụng bằng DSN quản trị rồi gọi `SET ROLE`.

```sh
export CRM_TEST_ADMIN_DSN='<disposable local PostgreSQL administrator DSN>'
python3 -B -m unittest discover -s tests -p test_postgres_material_requests.py -v
python3 -B -m unittest discover -s tests -p test_postgres_runtime_roles.py -v
python3 -B -m unittest discover -s tests -p test_postgres_browser_app.py -v
python3 -B -m unittest discover -s tests -p test_postgres_dossiers.py -v
python3 -B -m unittest discover -s tests -p test_postgres_boq.py -v
python3 -B -m unittest discover -s tests -p test_postgres_schedule.py -v
python3 -B -m unittest discover -s tests -p test_postgres_schedule_browser.py -v
python3 -B -m unittest discover -s tests -p test_postgres_diary.py -v
python3 -B -m unittest discover -s tests -p test_postgres_diary_browser.py -v
```

Cài dependency từ `foundation/browser-requirements.txt` cùng Playwright/Chromium đã pin trong CI. Bộ quyền kiểm tra các thao tác bị từ chối tại PostgreSQL, giả tài khoản qua `SET ROLE`, bảng tạm giả quyền, thứ tự khóa giữa lệnh và thu hồi thành viên. Bộ này cũng kiểm tra nâng cấp database từ 001–004 có lịch sử và biên nhận gửi lại lên bản hiện tại. Fixture được tạo trực tiếp theo định dạng cũ trước khi chạy dịch vụ sau nâng cấp bằng tài khoản runtime. Khi thiếu database, dùng bằng chứng CI của đúng commit và ghi rõ môi trường đã kiểm chứng.

`test_postgres_dossiers.py` kiểm tra luồng trình bản vẽ, trả bổ sung, trình lại, duyệt và đọc quyết định theo từng phiên bản trong Chromium 1440×900 và 390×844. Các ca HTTP kiểm tra quyền theo tài khoản và công trường, hộp việc cá nhân, phân trang lịch sử khi có phiên bản mới giữa hai lần đọc, quyết định cạnh tranh và gửi lại qua hai máy chủ độc lập. Các ca trình duyệt kiểm tra thẻ cũ không thể gửi bản soạn hoặc gửi lại khi thẻ khác đã đổi tài khoản. Bộ quyền kiểm tra PostgreSQL từ chối lùi trạng thái đã duyệt và từ chối ghi trạng thái với nhật ký thiếu hoặc sai thứ tự. Bộ `test_postgres_recovery.py` khôi phục lịch sử và biên nhận của từng lệnh hồ sơ vào cụm PostgreSQL 17 thứ hai, rồi kiểm tra lại quyền và tính bất biến của các bản ghi.

`test_postgres_boq.py` kiểm tra xem trước mà không ghi dữ liệu, lỗi theo dòng, tổng VND chính xác, nhập đồng thời, gửi lại sau lỗi và quyền đọc lịch sử. Bộ này kiểm tra nâng cấp schema 006 có dữ liệu lên 007 và luồng nhập trên Chromium ở cả hai kích thước viewport. [Hướng dẫn Pilot 0.6](../docs/pilot-0.6.md) có dữ liệu mẫu, quy tắc đơn vị và làm tròn, cùng cách nâng cấp schema thử nghiệm.

Các bộ kiểm thử tiến độ đi qua kế hoạch gốc có liên kết BoQ, quan hệ phụ thuộc và mốc. Chúng kiểm tra so sánh ngày theo phiên bản, giữ đúng phiên bản BoQ, giới hạn và quyền hiện tại, ghi đồng thời, gửi lại cùng khóa, nâng cấp từ schema 007 và sử dụng biểu đồ trên Chromium desktop và viewport điện thoại. [Hướng dẫn Pilot 0.7](../docs/pilot-0.7.md)

`test_postgres_diary.py` kiểm tra nhật ký hiện trường theo ngày nghiệp vụ Việt Nam: một công việc đã lập tiến độ, một tổ, công việc/nhân công/vật tư/điều kiện, trình–duyệt–mở lại, bản sửa bất biến, ghim phiên bản tiến độ và BoQ, gửi lại cùng khóa, xung đột phiên bản, giới hạn đầu vào, quyền hiện tại và nâng cấp từ schema 008 có dữ liệu. `test_postgres_diary_browser.py` đi qua luồng nhập trên Chromium 1440×900 và 390×844, mất biên nhận, đổi tài khoản và thu hồi quyền. [Hướng dẫn Pilot 0.8](../docs/pilot-0.8.md)

## M0 cũ

- `node --test tests/model.test.js`: 6 nhóm kiểm thử logic không cần thư viện bên ngoài.
- `CRM_URL=http://127.0.0.1:4173/ node tests/browser.cjs`: bản kịch bản browser tái sử dụng trên môi trường phát triển thông thường có sẵn Playwright và Chromium. Có thể đặt `CHROMIUM` là đường dẫn browser đã cài. Có thể đặt `CRM_ARTIFACTS` là thư mục ghi ảnh. Không dùng kịch bản này thay cho công cụ QA chính thức của Sites trong môi trường quản lý.
- Đã kiểm qua Chrome tại preview Sites: giao việc có phạm vi và tiêu chí, cập nhật trạng thái theo người được giao; tạo hồ sơ, trả bổ sung, gửi lại, rà soát và duyệt mô phỏng qua nhiều vai trò; nền tài chính riêng; hạn mức không vượt trong test logic; tổng tiền sau tải lại; không đưa dữ liệu gốc vào yêu cầu AI và đã sao chép thành công. Đã kiểm trang tổng quan 1363px. Chưa xác nhận Safari/iOS hay màn hẹp bằng thiết bị thật.
- Hàm ý dữ liệu: đây là bản thử dùng trình duyệt, các vai trò không xác thực. Không nhập hồ sơ, dữ liệu tài chính, hoặc tên người thật.
