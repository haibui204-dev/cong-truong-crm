# CRM công trường — Phạm vi sản phẩm và kiểm thử nghiệm thu

**Phạm vi quyết định:** thiết kế riêng cho quản lý xây dựng, tham khảo cách tổ chức luồng công việc trong tài liệu công khai FastCons/FastWork. Không sao chép giao diện, dữ liệu, mã nguồn, không tích hợp hay đăng nhập FastCons trong dự án này. **M0** là bản mô phỏng bằng dữ liệu giả; **M1** là nền đa người dùng đạt điều kiện tiền pilot; **M2** mới là pilot có kiểm soát. Tài liệu phân biệt mục tiêu và kết quả đã triển khai; đạt tiêu chí thiết kế không đồng nghĩa đã qua kiểm thử.

## 1. Bài toán và trục thiết kế

Chỉ huy trưởng cần biết việc nào sắp trễ và ai chịu trách nhiệm; người duyệt cần thấy đúng hồ sơ, chứng cứ còn thiếu và bước hiện tại; lãnh đạo cần nhìn được cam kết chi, phải trả và số tiền thực chi mà không phải dùng một hệ kế toán mới.

**Trục:** Công ty → Dự án → Hạng mục → Công việc / hồ sơ → Quyết định → Thực hiện và đối soát. Nhà cung cấp, thầu phụ và chủ đầu tư là các vai trò của một danh bạ đối tác; một đối tác có thể có vai trò khác nhau ở nhiều dự án. Màn hình mặc định là **Việc của tôi**, gồm việc đến hạn/quá hạn, hồ sơ tới lượt tôi và công văn cần xử lý. Không đặt số liệu kế toán hay marketing lên trước công việc hiện trường.

| Học từ tài liệu FastCons/FastWork | Quyết định cho CRM |
| --- | --- |
| Quản lý dự án có nhiều góc nhìn: danh sách, nguồn lực, tiến độ, bảng trạng thái; có nhật ký và so sánh kế hoạch/thực tế. [1], [2] | M0 lấy danh sách, cá nhân, trạng thái và hạn. M1 có hạng mục, mốc, nhật ký ngắn và chênh lệch ngày của từng mốc. Gantt/đường găng và kế hoạch khối lượng để sau. |
| Đề xuất có loại, người duyệt, người thực hiện, hạn và hồ sơ liên quan; sau duyệt vẫn có thể còn việc phải thực hiện. [3], [4] | Tách phê duyệt khỏi thực hiện và khỏi thanh toán. M0 mô phỏng một tuyến cố định; M1 hỗ trợ hai mẫu tuyến phê duyệt cấu hình trước, lưu phiên bản tuyến tại thời điểm gửi. |
| Đơn từ nhân sự có trường và điều kiện riêng. Công văn đi/đến có nghiệp vụ giao xử lý và phát hành. [5], [6] | Bắt đầu với 3 mẫu đề xuất (mua vật tư, thanh toán, phát sinh), 2 mẫu đơn (nghỉ phép, công tác) và luồng đơn giản công văn đến. Công văn đi ở pilot chỉ là ghi nhận nội bộ; không phát hành, trình ký số thực. |
| CRM của nhà cung cấp phân biệt chủ đầu tư, nhà thầu phụ/đội khoán, nhà cung cấp và đầu mối. [7] | Danh bạ tổ chức và đầu mối, gắn dự án và người phụ trách; không pipeline bán hàng, lead quảng cáo, email marketing. |
| Đã thanh toán theo nhà cung cấp dựa vào phiếu chi liên kết đơn mua; thầu phụ theo hợp đồng và đợt. [8], [9] | Bảng tài chính gọn theo từng chứng từ và phân bổ. Không suy ra tiền đã chuyển từ nút duyệt, số tổng dự án hoặc một khoản chuyển gộp chưa phân bổ. |

## 2. Chức năng và tiêu chí theo vai trò

| Cụm | Hành vi mong muốn | Mốc |
| --- | --- | --- |
| Việc của tôi | Ưu tiên quá hạn, hôm nay, 7 ngày tới; lọc dự án; bấm vào việc hoặc hồ sơ. Chỉ tính đến lượt duyệt hiện hành; không lặp mục đã đóng. Hiển thị giờ Việt Nam theo Asia/Ho_Chi_Minh. | Lát cắt M0; kiểm tra cách ly người dùng ở M1. |
| Dự án / hạng mục / công việc | PM lập hạng mục và giao một người chính; tiêu đề, mục tiêu, trong/ngoài phạm vi, hạn, kết quả cần nộp, tiêu chí nghiệm thu, phụ thuộc và người nghiệm thu. Hiện trường cập nhật trạng thái, ghi chú/vướng mắc; PM nghiệm thu và có thể mở lại kèm lý do. M0 có thể rút gọn trường. | M0 giao việc và cập nhật; M1 nghiệm thu, mốc và phụ thuộc đơn giản. |
| Đề xuất và đơn từ | Nháp → Gửi/chờ duyệt → Duyệt, Trả bổ sung hoặc Từ chối. Trả/từ chối phải ghi lý do; gửi lại tạo phiên bản mới, giữ bản cũ. Khi cần thực hiện: Đã duyệt → Đang thực hiện → Hoàn tất. Một người có quyền bấm xác nhận; không cho ChatGPT quyết định thay. | M0 mô phỏng tuyến cố định; M1 định tuyến và kiểm tra quyền máy chủ. |
| Công văn | Nhận → Giao người xử lý + hạn → Đã xử lý. Có mã/số đến, ngày nhận, đơn vị gửi, tóm tắt, hồ sơ hoặc nhiệm vụ liên quan, lịch sử xử lý. Không gọi thao tác “đã xử lý” là ký, phát hành hoặc phê duyệt. | M1 nếu M0 chỉ mô phỏng trong danh sách hồ sơ. |
| Tài chính tối giản | Thể hiện dự toán/quỹ kế hoạch, đề xuất chưa duyệt, số duyệt/cam kết, phải thu/phải trả ghi nhận, thực thu/thực chi đã xác minh, và còn phải thu/trả. Theo dự án, đối tác, chứng từ, ngày chốt. Không cộng đại số các số dư khác bản chất. | M0 hiển thị tách sổ khỏi duyệt; M1 nhập/đối soát thu chi theo chứng từ. |
| Danh bạ | Chủ đầu tư, NCC, thầu phụ/đội khoán. Tổ chức có mã không trùng; đầu mối được quản lý quyền xem, tìm được dự án liên quan. Chỉ giữ liên hệ cần cho công việc. | M0 danh bạ mẫu; M1 quản trị và danh sách liên kết. |
| Trợ lý lập kế hoạch/rà soát | Chuẩn bị bản tóm tắt an toàn để người dùng sao chép vào ChatGPT sau khi kiểm tra. ChatGPT lập nháp scope/việc/test, hoặc nêu lệch số liệu, chứng cứ thiếu và câu hỏi. Người có quyền duyệt việc/hồ sơ tại CRM; gán việc thật hoặc ghi nhận tài chính không tự chạy từ câu trả lời. | M0 không API; M1 có lưu nháp và người xác nhận, nếu cần. |

### Chứng từ, số liệu và chỉ báo

- **Đã duyệt ≠ đã ghi nhận nợ ≠ đã trả tiền.** Bản duyệt chỉ thể hiện quyết định. Số dư chứng từ = số phải thu/trả đã ghi nhận − số phân bổ thực thu/chi đã xác minh − khoản cấn trừ hợp lệ. Nếu thiếu chứng cứ hiện rõ “chưa đối soát”, không mặc định bằng 0.
- Ví dụ giả lập: đề nghị chi được duyệt **11.000.000 ₫**, Kế toán ghi nhận phải trả **10.000.000 ₫**, phân bổ chi đã xác minh **4.000.000 ₫**; còn **6.000.000 ₫**. Phần cam kết và công nợ không cộng với nhau. Một khoản chuyển gộp phải chia theo chứng từ; tạm ứng và giữ lại bảo hành tách riêng khỏi thực trả/được cấn trừ.
- VND lưu số nguyên, không dùng số thực cho tiền; thời điểm lưu chuẩn UTC, ngày/giờ thao tác hiển thị giờ Việt Nam. “% công việc đóng” = số việc hoàn tất chia số việc trong phạm vi, không gọi là “% khối lượng thi công”. Khi phạm vi trống, hiển thị “chưa có công việc”.
- Hồ sơ tài chính tài liệu hóa nguồn và ngày chốt. Không chuyển số dư theo trạng thái FastCons hoặc kế toán mà chưa được đối soát, không coi sản phẩm là hệ thống sổ cái.

## 3. Gói giao việc và điều kiện bàn giao

| Gói | Vai trò chịu trách nhiệm | Công việc và kết quả nghiệm thu | Phụ thuộc |
| --- | --- | --- | --- |
| WP01 • Quy trình pilot | Quản lý dự án / Product | Chốt bản đồ một dự án mẫu, vai trò, loại hồ sơ và ma trận chuyển trạng thái. Giao 1 người rõ trách nhiệm cho từng tác vụ; xác nhận danh sách vấn đề chưa quyết định. | Không |
| WP02 • Nền dữ liệu và quyền | Kỹ sư dữ liệu + backend | Mô hình người dùng/phạm vi dự án, hạng mục/việc, mẫu/phiên bản hồ sơ, bước duyệt, đối tác/số dư. Cưỡng chế quyền theo công ty, dự án, tài liệu và chức năng ở máy chủ; mỗi quyết định ghi người, giờ, phiên bản, trạng thái trước/sau và lý do. | WP01 |
| WP03 • Dự án và giao việc | Frontend + backend | Tạo dự án/hạng mục, giao việc, xem Hộp việc, cập nhật, mở lại và nghiệm thu. PM và người hiện trường hoàn thành kịch bản trên điện thoại mà không cần hướng dẫn từng nút. | WP02 cho M1; M0 chạy độc lập với dữ liệu giả |
| WP04 • Đề xuất, đơn từ, công văn | Backend + nghiệp vụ | Biểu mẫu khởi đầu và hộp duyệt. Trả lại có lý do; nộp lại lưu phiên bản; quyết định trái quyền bị chặn; công văn giao xử lý không sinh phê duyệt. | WP01, WP02 |
| WP05 • Tài chính và đối tác | Chuyên gia dữ liệu + kế toán pilot | Hai chiều phải thu/phải trả; liên kết chứng từ và phân bổ, loại trùng; đối soát bằng dữ liệu giả có chứng cứ, tạm ứng, thanh toán một phần và khoản giữ lại. | WP02, WP04 |
| WP06 • Gói ChatGPT | PM + QA | Mẫu plan/review chỉ trích các số đếm, mã giả, điều kiện và câu hỏi đã chọn; màn xem trước và nút sao chép. Không xuất tệp gốc, liên hệ, thông tin ngân hàng hoặc token. Output là nháp, không thể cấp quyền hoặc làm thay đổi quyết định. | WP01; M1 duyệt danh mục trường cho phép |
| WP07 • UAT và vận hành | QA + chủ dự án | Chạy ma trận nghiệm thu; kiểm tra sao lưu/khôi phục thử, phân quyền chéo dự án, lưu vết và hướng dẫn khi ChatGPT không sẵn sàng. | WP02–06 |

Đây là **phân công theo vai trò**, chưa giao người thật, gửi thư hay sửa FastCons. Mẫu việc bàn giao: **mục tiêu • trong/ngoài phạm vi • 1 người chịu trách nhiệm • hạn • đầu ra • điều kiện nghiệm thu • phụ thuộc • người kiểm tra**.

## 4. Kịch bản qua cổng

1. **M0, thử luồng với dữ liệu giả:** tạo hoặc chọn dự án; giao việc có hạn và người chịu trách nhiệm; tìm từ Hộp việc; chuyển trạng thái; tải lại để kiểm tra lưu; tạo hồ sơ và thực hiện quyết định mô phỏng. Đối chiếu số dư ví dụ (hoặc số seed tương ứng), bảo đảm duyệt không phát sinh thu/chi. Soạn gói ChatGPT và rà từng trường, không gửi tự động. Kiểm tra màn nhỏ, bàn phím, biểu mẫu thiếu trường, dữ liệu tải lại và thông báo khi lưu không khả dụng. M0 không xác nhận phân quyền, đồng bộ hoặc sao lưu dùng thật.
2. **M1, trước dữ liệu thật:** hai dự án và các vai trò khác nhau; người ngoài không đọc được chi tiết hoặc tài liệu kể cả từ URL trực tiếp. Người tạo không tự duyệt hồ sơ thuộc diện tách trách nhiệm; người duyệt sai bước bị từ chối. Hai người thao tác đồng thời chỉ có một quyết định hợp lệ; gửi lại yêu cầu không tạo hai lần chi. Tệp đính kèm lưu riêng tư; phân quyền, giới hạn loại/kích thước, lưu dấu vết tải xuống và kiểm soát quyền tập trung. Khôi phục thử dữ liệu pilot ở môi trường tách biệt; kiểm tra hạng mục lưu hồ sơ/số liệu, phiên bản, audit và tham chiếu sau phục hồi.
3. **M2, pilot giới hạn:** một dự án, nhóm được chỉ định, tối đa ba mẫu nghiệp vụ trọng tâm theo quyết định của người dùng. Chủ dự án và Kế toán đối chiếu một kỳ mẫu song song, không coi CRM là nguồn sổ cái. Đề xuất đo: ≥90% việc đang mở có người chịu trách nhiệm và hạn; 100% quyết định mẫu truy được phiên bản và người duyệt; 100% mẫu số tiền đối soát khớp chứng từ; 0 lỗi chéo quyền. Đo đường cơ sở và thống nhất trước các ngưỡng, chưa coi chúng là kết quả. Nếu lệch số tiền hoặc lỗi truy cập, dừng mở rộng, sửa và nghiệm thu lại.
4. **Sau pilot:** xem xét nhật ký nâng cao, Gantt, thông báo có độ tin cậy và nhập dữ liệu chính thức có phê duyệt. Không nằm trong M0/M1: bảng lương, sổ kế toán, lập hóa đơn thuế, quản lý kho chi tiết, chữ ký số/phát hành, thanh toán ngân hàng, CRM bán hàng đầy đủ, đồng bộ FastCons.

## 5. Dùng quota ChatGPT đúng chỗ

Dùng ChatGPT/Work trong phiên tương tác, theo quyền và giới hạn của tài khoản, cho hai việc: **plan** (tách epics → công việc → test và ước lượng theo giả định), **review** (chất vấn scope, chất lượng dữ liệu, nghiệm thu và rủi ro). Ứng dụng chạy độc lập khi hết quota hoặc không dùng ChatGPT. Khi gói rà soát có nội dung tự do, người dùng phải xem trước và loại bỏ dữ liệu thật; ưu tiên dữ liệu giả hoặc trường được phép rõ ràng. Không tự dùng cookie/cơ chế phiên, không chạy phê duyệt, nhắc việc hoặc kế toán bằng model. Nếu muốn gọi API tự động về sau, đó là một quyết định riêng về luồng dữ liệu, bảo mật và ngân sách. [OpenAI phân biệt thanh toán ChatGPT và API][10]; quyền lợi API của gói đủ điều kiện, nếu có, vẫn thuộc tổ chức API riêng, không phải quota trong ChatGPT. [11]

## Tài liệu công khai đối chiếu

[1]: https://helpfastcons.fastwork.vn/huong-dan-module-khac/module-work/projects-teams/cach-theo-doi-bao-cao-thuc-hien-cong-viec "FastCons: công việc và dashboard"
[2]: https://helpfastcons.fastwork.vn/huong-dan-chi-tiet/quan-ly-tien-do-thi-cong/theo-doi-tien-do-thi-cong-tren-web-app "FastCons: kế hoạch và nhật ký thi công"
[3]: https://helpfastcons.fastwork.vn/huong-dan-chi-tiet/tien-ich/quan-ly-de-xuat-and-phe-duyet "FastCons: đề xuất và phê duyệt"
[4]: https://helpfastcons.fastwork.vn/huong-dan-module-khac/module-work/request/danh-cho-van-hanh-de-xuat "FastCons: vận hành đề xuất"
[5]: https://helpfastcons.fastwork.vn/huong-dan-module-khac/module-hrm/cham-cong-va-don-tu-cham-cong/huong-dan-tao-cac-loai-don-tu-va-cac-truong-hop-ap-dung "FastCons: các loại đơn từ"
[6]: https://fastwork.vn/dispatch/ "FastWork: luồng công văn"
[7]: https://helpfastcons.fastwork.vn/huong-dan-module-khac/module-crm/quan-ly-khach-hang-customer "FastCons: quản lý khách hàng"
[8]: https://helpfastcons.fastwork.vn/huong-dan-chi-tiet/quan-ly-vat-tu/chung-tu-ghi-no-phai-tra-don-mua-+-theo-doi-cong-no-voi-ncc "FastCons: công nợ nhà cung cấp"
[9]: https://helpfastcons.fastwork.vn/huong-dan-chi-tiet/quan-ly-hop-dong-giao-thau/lap-phieu-chi-thanh-toan-nha-thau-phu "FastCons: thanh toán nhà thầu phụ"
[10]: https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform "OpenAI: thanh toán ChatGPT và API"
[11]: https://help.openai.com/en/articles/20001626-api-credits-benefit-for-eligible-chatgpt-subscriptions "OpenAI: quyền lợi API cho gói đủ điều kiện"
