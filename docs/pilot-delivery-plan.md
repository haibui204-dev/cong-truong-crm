# Kế hoạch giao hàng · M1 Công Trường CRM

**Đích:** nghiệm thu end-to-end một pilot nội bộ bằng dữ liệu giả, có thể chạy lại từ checkout mới theo hướng dẫn. Không coi đây là production và không yêu cầu nhắc giữa các sprint. GitHub riêng tư là nơi lưu mã, trạng thái và bằng chứng. Bản demo M0 đang host không thay đổi. Chỉ việc đưa dữ liệu thật vào, mở quyền truy cập hoặc đưa ra production mới cần quyết định riêng của chủ dự án.

## Các vòng và đường găng

| Vòng, người chủ trì | Bàn giao | Tiêu chí chuyển vòng |
|---|---|---|
| S1 · Ứng dụng/QA | Hai công trường; PM giao việc theo phạm vi, hạn, tiêu chí hoàn thành; người nhận cập nhật | Tách dữ liệu A/B; lưu được lịch sử sau restart; chỉ một cập nhật đồng thời thành công. Có mã và bằng chứng tại PR #1. |
| S2 · Backend/QA | Nháp → trình mua vật tư → trả bổ sung → trình lại → quyết định | Bản trình và quyết định bất biến; chỉ quản lý khác người lập được duyệt; chặn đọc sai dự án/tự duyệt/duyệt trùng. Duyệt không ghi tiền. Xem `sprint-02.md`. |
| S3 · Dữ liệu/Ứng dụng | Danh bạ nhà cung cấp tối thiểu; ghi nghĩa vụ riêng theo bản duyệt; ghi nhận thực chi từng phần với mã chứng từ; số dư theo dự án | 900.000đ được duyệt vẫn là 0đ nghĩa vụ đến khi ghi nhận. Ghi 900.000đ, chi 400.000đ rồi 500.000đ cho ra tồn 500.000đ rồi 0đ. Từ chối chứng từ/số duyệt trùng, vượt phải trả, ghi ngoài quyền; đối soát sau restart. Không chuyển tiền. |
| S4 · Ứng dụng/Nghiệp vụ | Mẫu đơn không tài chính (xin đi công tác), công văn đến với người xử lý/hạn riêng, hộp cá nhân tổng hợp việc/hồ sơ/công văn theo hạn; mẫu lập kế hoạch và rà soát ChatGPT, sao chép thủ công | Đơn phi tài chính và công văn không tạo nghĩa vụ. Người ngoài không đọc hồ sơ bằng URL trực tiếp. Hộp cá nhân chỉ có việc đúng vai trò. Mẫu sao chép dùng danh sách trường cho phép; loại tên, tệp, số tiền và mã nội bộ. Không gọi API AI. |
| S5 · QA/Điều phối | Kiểm thử từ bản checkout mới, browser desktop và viewport điện thoại; diễn tập sao lưu/khôi phục; biên bản GO/NO-GO | Luồng vai trò/đối soát đi từ đầu đến cuối; 0 lỗi quyền nghiêm trọng, 0 đồng chênh đối soát; tái tạo DB từ bản sao được xác minh; không chạy nhầm bằng lệnh production. Lỗi không đạt có trạng thái và bước khắc phục, không tuyên bố GO. |

Phụ thuộc: S1 → S2 → S3; S4 dùng quyền S1/S2; S5 chạy trên bản tích hợp S1–S4. Những vai trò trên mô tả trách nhiệm, chưa phân công con người hoặc gửi thông báo ra ngoài. Hạng mục ngoài M1: nhập thật từ FastCons, tự động hóa duyệt, tệp đính kèm thật, VAT/sổ cái, ký số, SSO, production và tích hợp thanh toán.

## Cách vận hành

1. Chọn lát cắt nhỏ nhất đáp ứng nghiệm thu; ghi giới hạn và kiểm thử trước hoặc cùng lúc viết mã.
2. Làm trên nhánh riêng; sau khi kiểm tra hồi quy thì đưa lên draft PR hoặc cập nhật draft đúng sprint. Ghi SHA, lệnh chạy, dữ liệu thử, kết quả đạt/chưa đạt và bằng chứng không chứa bí mật. PR phụ thuộc dùng base đúng sprint trước; nếu base thay đổi, kiểm tra lại trước khi cập nhật, không force-push.
3. Review theo vai trò và retro ngắn; chọn hạng mục chưa đạt hoặc vòng tiếp theo ngay, không chờ lời nhắc. Không tự merge vào `main`, không tự xuất bản hoặc biến một kiểm thử thất bại thành PASS.
4. Báo người dùng khi có mốc chạy được, mốc QA hoặc blocker phải quyết định; không gửi cập nhật mỗi lần kiểm tra. Sau khi bàn giao M1, dừng vòng tự chạy. Pilot dữ liệu thật là mốc sau và cần xác nhận phạm vi một dự án, người dùng, nơi lưu và chính sách dữ liệu.

## Điểm chốt M1

Bàn giao một commit ứng viên trên nhánh riêng, hướng dẫn chạy, biên bản kết quả theo tiêu chí, giới hạn và danh sách điều kiện chuyển sang pilot thật. Nếu chưa thể thử thiết bị vật lý, ghi rõ môi trường giả lập; không mô tả như thiết bị thật. Nếu chưa thể phục hồi hoặc còn lỗi quyền, ghi NO-GO và thực hiện vòng sửa độc lập trước bàn giao.

## Bổ sung sau khi chọn công trường tham chiếu

**S6 · Hồ sơ thanh toán nhiều bước:** tạo mẫu tổng quát từ cấu trúc một công trường. Bốn vai thực hiện lần lượt, có nhật ký, không sai quyền/nhảy bước/duyệt trùng, trạng thái “Đã phê duyệt” khác “Hoàn thành”, không tự ghi thực chi. Chạy kiểm thử chung cùng cổng S5 trên ứng viên mới. Các mẫu hợp đồng, kỹ thuật, tạm ứng và quyết toán/hóa đơn còn ở mức phân loại, chưa vận hành; không lưu hồ sơ nguồn trong repo. Chỉ dừng vòng phát triển sau khi có biên bản S5–S6 hoặc blocker cần xác nhận.
