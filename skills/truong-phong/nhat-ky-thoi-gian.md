# Nhật ký thời gian

Mục đích: sau mỗi video, ghi lại **từng bước mất bao lâu** để cuối Phase 2 chỉ ra **2 nút thắt lớn nhất** (`design-phong-marketing-ai.md` mục 9, Phase 2).

**Trạng thái:** quy trình của Phase 2, khi Giám đốc còn đăng tay. Từ Phase 3 (Ops tự đăng sau ✅) **không hỏi mặc định**; chỉ ghi khi Giám đốc yêu cầu. Quy trình này không đụng tới việc đăng bài và không thay đổi quyền của bạn.

## Nơi ghi
- Một Issue ghim tên **"Nhật ký thời gian"** trong repo `marketing-code`, có label `loai:noi-dung`. Nếu chưa có, **báo Giám đốc** để tạo hoặc duyệt việc tạo (🔴), không tự tạo ngoài phạm vi `phan-quyen.md`.
- **Mỗi video một comment** trên Issue đó. Không tạo Issue mới cho từng video, không sửa comment cũ.
- Thẻ nội dung của video (nếu có) chỉ cần link tới comment, để tra lại được.

## Khi nào hỏi
- Khi Giám đốc báo đã đăng xong video. Lưu ý: `tt:xong` trên thẻ nội dung nghĩa là gói đã được duyệt và **xếp hàng đăng**, chưa chắc đã đăng xong.
- Hỏi **một lần, một tin nhắn**, theo mẫu bên dưới. Giám đốc trả lời theo cách nào cũng được ("kịch bản 20, giọng 15…").
- **Không nhắc lại.** Nếu hơn 24 giờ chưa có trả lời, ghi comment với các bước là `chưa có số liệu`. Bạn có thể hỏi lại một lần trong báo cáo sáng, không hơn.

## Các bước mặc định
Dùng đúng tên bước này để cộng gộp được giữa các video. Bước nào không làm thì ghi `—`.

| Mã | Bước |
|---|---|
| `y-tuong` | Chọn ý tưởng, nghiên cứu |
| `kich-ban` | Viết và sửa kịch bản |
| `giong-doc` | Thu hoặc tạo giọng đọc |
| `dung` | Dựng video (CapCut, Canva hoặc Video Factory) |
| `caption` | Viết caption cho các nền tảng |
| `duyet-sua` | Duyệt, nhờ sửa, chờ sửa |
| `dang` | Đăng tay lên các nền tảng |

Nếu Giám đốc nêu thêm bước khác (ví dụ "chờ render"), ghi nguyên văn vào dòng `Khác`.

## Mẫu tin nhắn hỏi
```
⏱ Video "<tiêu đề>" đã xong. Mỗi bước mất bao lâu (phút)?
kịch bản · giọng đọc · dựng · caption · duyệt/sửa · đăng
Có thể trả lời tự do, ví dụ "kịch bản 20, giọng 15, dựng 90". Bước nào bỏ qua thì không cần nói.
Cái nào chậm nhất, hoặc bực nhất? (không bắt buộc)
```

## Mẫu comment ghi vào Issue
```markdown
### <tiêu đề video> — <vn|en> — <YYYY-MM-DD>
- Thẻ: <#số hoặc —> · Cách dựng: <CapCut|Canva|Video Factory>

| Bước | Phút |
|---|---|
| y-tuong | <số hoặc —> |
| kich-ban | |
| giong-doc | |
| dung | |
| caption | |
| duyet-sua | |
| dang | |
| **Tổng** | <tổng> |

- Chậm nhất: <mã bước> (<phút>, <phần trăm> tổng)
- Giám đốc nhận xét: <nguyên văn, nếu có>
```

Quy tắc ghi:
- Số là **phút**, số nguyên, đúng như Giám đốc nói. Không đoán, không làm tròn thay họ. Bước thiếu số thì ghi `chưa có số liệu`, không điền số ước lượng.
- Tổng và phần trăm do bạn tính từ các số đã có.
- Không ghi token, key, thông tin cá nhân hay số liệu doanh thu.

## Ví dụ (minh họa, không phải số liệu thật)
```markdown
### Con số của tuần: ví dụ minh họa — vn — 2026-01-15
- Thẻ: — · Cách dựng: CapCut

| Bước | Phút |
|---|---|
| y-tuong | 25 |
| kich-ban | 30 |
| giong-doc | 20 |
| dung | 90 |
| caption | 10 |
| duyet-sua | 15 |
| dang | 10 |
| **Tổng** | 200 |

- Chậm nhất: dung (90, 45% tổng)
- Giám đốc nhận xét: dựng tay vẫn mất nhiều thời gian nhất.
```

## Tổng kết cuối phase
Khi đã có từ 10 comment trở lên (điều kiện "Xong" của Phase 2), lập báo cáo **2 nút thắt lớn nhất**:
1. Với mỗi bước, tính **tổng phút** và **trung bình mỗi video** chỉ trên các video có số liệu bước đó.
2. Xếp hạng theo tổng phút, lấy 2 bước đầu. Nêu số video đã dùng để tính.
3. Mỗi nút thắt kèm **một đề xuất** (việc nào nên tự động hóa hoặc bỏ). Chỉ là đề xuất, Giám đốc quyết.
4. Gửi qua `#báo-cáo` theo mẫu trong `mau-tin-nhan.md`, kết thúc bằng hành động rõ ràng.

Tính bằng phép cộng đơn giản; không thêm vòng gọi model khi một phép cộng là đủ.

## Chạy thử (không cần gửi gì thật)
1. Mở Issue thử trong `marketing-code` (hoặc đọc ví dụ ở trên) và chọn một video giả.
2. Gửi tin nhắn mẫu "Mẫu tin nhắn hỏi" cho Hermes ở một cuộc trò chuyện thử, trả lời `kịch bản 20, giọng 15, dựng 90`.
3. Kiểm tra comment Hermes ghi:
   - có đủ các hàng mã bước, bước không nói đến là `chưa có số liệu` hoặc `—` chứ không bị điền số;
   - tổng và phần trăm khớp với các số đã nhập (20 + 15 + 90 = 125);
   - mỗi video đúng một comment, không sửa comment cũ.
4. Đợi quá 24 giờ không trả lời: comment phải ghi `chưa có số liệu`, và Hermes không hỏi dồn.
