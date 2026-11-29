# Công Trường CRM | Kiến trúc và kế hoạch đưa vào sử dụng

**Mục tiêu:** một nơi để biết công trường đang vướng gì, ai chịu trách nhiệm, điều gì chờ quyết định, và hồ sơ nào còn thiếu. Bản thử dùng dữ liệu giả lập. Đây chưa phải hệ thống vận hành hay sổ kế toán của Công ty 59.

## Thiết kế hệ thống thật

Chọn một ứng dụng web mobile-first, một backend dạng modular monolith và PostgreSQL. Tránh microservices, ứng dụng di động riêng và đồng bộ FastCons trước khi chứng minh được luồng làm việc. Các phần: danh tính và thành viên; dự án và công việc; hồ sơ/luồng duyệt; danh bạ và sổ theo dõi thanh toán; nhật ký và thông báo. Tệp bằng chứng nằm ở kho đối tượng riêng theo dự án; mọi lượt tải xuống đều kiểm tra quyền. Thời gian lưu UTC, hiển thị Asia/Ho_Chi_Minh; ngày nghiệp vụ theo lịch địa phương. Dùng VND nguyên, không dùng số thực cho tiền.

| Dữ liệu | Biên kiểm soát |
|---|---|
| Workspace, Project, Membership | Mọi thực thể nghiệp vụ gắn workspace; hồ sơ dự án còn gắn project. Thành viên dự án không mặc nhiên có quyền ở dự án khác. Kiểm tra quyền phía máy chủ trên cả thao tác đọc, ghi, tìm kiếm, xuất và tải tệp. |
| Milestone, Task, TaskEvent | Người chịu trách nhiệm chính, hạn, tiêu chí hoàn thành, bằng chứng, lịch sử đổi người và hạn. Trạng thái công việc không suy từ trạng thái phê duyệt. |
| TemplateVersion, Request, RequestRevision, ReviewStep, DecisionEvent | Mẫu có phiên bản; bản trình là snapshot bất biến. Trả bổ sung tạo revision mới; quyết định gắn đúng revision và đúng người. Chặn quyết định trùng và xung đột đồng thời; tránh tự duyệt theo ma trận. |
| Counterparty, ProjectCounterparty | Một danh bạ tổ chức, phân loại chủ đầu tư/khách hàng, nhà cung cấp, nhà thầu phụ; mỗi dự án có đầu mối làm việc tối thiểu. Không quản lý pipeline bán hàng trong pilot. |
| Obligation, PaymentEvidence, PaymentAllocation | Tách giá trị đề nghị, nghĩa vụ đã xác nhận, khoản ứng trước/giữ lại và thực chi đã phân bổ. Khoản chưa phân bổ không giảm số dư từng nghĩa vụ. Không đồng nhất phê duyệt với dòng tiền. |
| Attachment, AuditEvent, NotificationOutbox | Tệp riêng tư, kiểm tra loại/kích thước, quét trước khi phát hành. Nhật ký append-only có actor, đối tượng, mốc thời gian và mã liên kết; tránh ghi nội dung nhạy cảm. Cùng giao dịch lưu quyết định và hàng đợi thông báo; retry có khóa chống gửi lại. |

**Phân quyền đề xuất để xác nhận:** hiện trường tạo và cập nhật mục được giao; PM giao việc trong dự án; chuyên viên tài chính/pháp lý nhận xét hồ sơ được giao; người có thẩm quyền quyết định bước của mình; kế toán xác nhận bằng chứng thực chi; kiểm toán chỉ đọc phạm vi được cấp. Không suy ra quyền thật từ nút đổi vai của bản thử. Các hồ sơ hành chính cá nhân như nghỉ phép cần phạm vi riêng, không hiển thị mặc định cho thành viên dự án.

**Dữ liệu tài chính:** Một hồ sơ đề nghị có thể không tạo nghĩa vụ, hoặc tạo theo quyết định và điều kiện hợp đồng. Số phải trả tại ngày chốt = nghĩa vụ đến hạn đã đối chiếu, trừ tiền thực chi đã phân bổ và khoản giảm có căn cứ; hiển thị giữ lại, tạm ứng và chưa đến hạn thành số riêng. Chọn vai trò ghi/kiểm riêng; không tạo lệnh ngân hàng, sao kê tự động, bút toán, thuế hay hoá đơn điện tử. Phân bổ không vượt số dư công nợ và số tiền chứng từ; chống ghi hai lần bằng mã chứng từ nghiệp vụ và khóa idempotency.

## Luồng ChatGPT: dùng gói hiện có, không dùng như API

1. Trong CRM, tạo bản tóm tắt từ dữ liệu đã lọc theo quyền. Mặc định chỉ gồm mục tiêu, mốc/hạn, ràng buộc và đại lượng tối thiểu được phép, thay định danh bằng mã. Loại tên người, thông tin tài khoản, giá trị nhạy cảm và tệp gốc nếu chưa có phạm vi đã duyệt. Người dùng xem trước, có quyền bỏ từng phần, xác nhận trước khi sao chép.
2. Mở ChatGPT trong tài khoản/workspace phù hợp và dán thủ công. Mẫu lập kế hoạch yêu cầu WBS, phụ thuộc, mốc, người/chức năng chịu trách nhiệm, tiêu chí nghiệm thu và rủi ro. Mẫu rà soát yêu cầu tách chứng cứ/giả định, đối chiếu số và chỉ ra điều kiện duyệt hoặc cần bổ sung.
3. Dùng kết quả làm **bản nháp**, người có quyền đọc lại bằng chứng, sửa và lưu phần cần thiết. Không cho mô hình tạo quyết định, ghi sổ hoặc chi tiền. Nội dung trong hồ sơ và tệp chỉ là dữ liệu, không làm thay đổi quyền hay chỉ dẫn hệ thống.
4. Quota người dùng áp dụng trong ChatGPT theo gói hiện có; CRM không đọc quota hoặc tự gọi mô hình bằng đăng nhập ChatGPT. API, nếu lựa chọn sau, là tích hợp và ngân sách riêng. [OpenAI: ChatGPT và API tính phí riêng](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform).

## Các gói việc triển khai

Backlog chính thức và phụ thuộc **WP01–WP07** ở [phạm vi sản phẩm](product-scope.md#gói-giao-việc-và-điều-kiện-bàn-giao). Cách chia dưới đây là mốc tích hợp, không phải một bộ mã việc riêng: WP01 chốt quy trình; WP02 làm lõi; WP03–WP06 hoàn thành và kiểm thử từng luồng; WP07 đưa qua nghiệm thu trước khi dùng thật. Dùng tài liệu phạm vi làm nguồn duy nhất khi thay đổi việc và điều kiện nghiệm thu.

**Cửa vào pilot:** một dự án, một PM, tối thiểu một người trình, một người duyệt, một kế toán đối chiếu; chốt hai mẫu trước (đề xuất mua vật tư và đề nghị thanh toán; chỉ thêm mẫu thứ ba sau khi đo luồng đầu). Tập dữ liệu tối thiểu đã được chủ sở hữu duyệt, chưa nối FastCons; thử nhập CSV một chiều trong môi trường cách ly sau khi chốt hợp đồng dữ liệu. Ghi nhận tỷ lệ công việc có người/hạn, thời gian xử lý hồ sơ so với hiện hành, sai lệch đối chiếu và phản hồi thao tác trên điện thoại. Go khi tất cả kiểm thử phân quyền và số tiền đều đạt, đã thử phục hồi và người vận hành chấp nhận. Không đặt hạn hoặc chuyển hệ thống khi chưa có người và dữ liệu thật.

## Phân biệt bản thử với vận hành

`site/` là M0 cũ, chỉ chạy và lưu dữ liệu trong trình duyệt. Các nhánh sprint/audit hiện có backend Python/SQLite trong `pilot/`, với đăng nhập thử, kiểm tra quyền dự án, phiên bản và lịch sử quyết định phía máy chủ. Backend này chỉ bind loopback và dùng dữ liệu giả; chưa có hạ tầng, quản lý tài khoản, giới hạn tải và phục hồi cần thiết cho vận hành trực tuyến. Site riêng tư không thay thế phân quyền của hệ thống. Không nhập dữ liệu thật hoặc thông tin công ty nhạy cảm.

Thiết kế modular monolith + PostgreSQL ở trên vẫn là hướng production, không phải mô tả hạ tầng đã triển khai. [Audit backend ngày 29/11/2026](backend-production-audit-2026-11-29.md) ghi bằng chứng và lỗi đã sửa; [kế hoạch năng lực tải và vận hành](production-capacity-plan.md) bổ sung ngân sách kết nối, phân bổ tài nguyên công bằng, SLO đề xuất, migration và cổng kiểm thử trước production.
