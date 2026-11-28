# Sprint 03 · Đối soát nghĩa vụ và thực chi

**Mục tiêu:** duyệt hồ sơ không ghi nhận tiền. Sau quyết định, người có quyền mới ghi nghĩa vụ riêng, chọn nhà cung cấp cùng dự án và đối soát từng chứng từ. Sandbox dữ liệu giả, không chuyển tiền.

## Kết quả nghiệm thu

- Có nhà cung cấp theo dự án. Chỉ quản lý dự án xem hoặc ghi sổ đối soát trong sandbox. Vai trò kế toán độc lập chưa có.
- Chỉ ghi nghĩa vụ từ đúng bản mua vật tư đã duyệt, không ghi trùng. Máy chủ lấy số tiền từ bản đã trình, không tin số do giao diện gửi.
- Đề xuất 900.000 đ sau khi duyệt không tạo nghĩa vụ. Bước ghi nhận riêng sinh 900.000 đ. Hai lần thực chi 400.000 đ và 500.000 đ cho số còn phải trả 500.000 đ rồi 0 đ. Mở lại máy chủ giữ số và hai mã chứng từ.
- Mã chứng từ được chuẩn hóa chữ hoa và là duy nhất trong dự án. Chặn chứng từ trùng, số lẻ và thực chi vượt dư. Hai thao tác 600.000 đ đồng thời trên nghĩa vụ 900.000 đ: giữ đúng một thao tác, còn 300.000 đ.
- Tích hợp HTTP 12/12 với dữ liệu giả. Hồi quy M0 6/6; kiểm tra cú pháp JavaScript đạt. Chưa thử thao tác giao diện trên trình duyệt ở sprint này.

## Demo

Chạy sandbox theo [Sprint 01](sprint-01.md). Dùng `site-a` trình đề xuất 900.000 đ, `pm-a` duyệt. Ở mục **Nghĩa vụ và thực chi**, xác nhận chưa có nghĩa vụ; thêm một nhà cung cấp mẫu, chọn hồ sơ đã duyệt và ghi nhận nghĩa vụ. Ghi hai mã chứng từ giả khác nhau cho 400.000 đ và 500.000 đ. Tải lại và xem cả hai chứng từ. Không dùng mã chứng từ, tên nhà cung cấp hay số thanh toán thật.

```sh
python3 -B tests/test_pilot_server.py -v
node --check pilot/ui.js
node --test tests/model.test.js
```

## Retro

- Phân biệt số đã duyệt, nghĩa vụ và thực chi trên UI. Mỗi chứng từ thử hiện chỉ thuộc một nghĩa vụ; chưa có phân bổ nhiều khoản, bút toán đảo, sổ cái hay xác minh chứng từ thực tế.
- S4 tiếp tục theo [kế hoạch M1](pilot-delivery-plan.md): đơn đi công tác không tài chính, công văn đến, hộp cá nhân và mẫu ChatGPT chỉ sao chép thủ công.
