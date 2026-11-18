---
phase: 05
title: "Lịch đăng theo giờ (bản nhỏ)"
status: pending
risk: high
depends_on: [02]
---

# Phase 05: lịch đăng theo giờ

## Kết quả nghiên cứu (2026-11-18)
- Không có nghiên cứu riêng cho khán giả Việt Nam. Các nghiên cứu lớn (Buffer, SocialPilot với khoảng 301k video)
  thấy Shorts mạnh nhất vào **chiều tối thứ Năm và thứ Sáu theo giờ địa phương của khán giả**: 16–19 giờ, và
  18–23 giờ cũng tốt. Các nguồn không thống nhất về giờ chính xác.
- Cả các nghiên cứu đều kết luận dữ liệu riêng của kênh mới là quyết định cuối. Repo đã có Analyst
  (`services/ops/analyst`).

Nguồn:
- https://www.socialpilot.co/insights/best-time-to-post-on-youtube
- https://www.hopperhq.com/blog/best-time-to-post-youtube-shorts/
- https://metricool.com/best-time-to-post-on-youtube/

## Giả thuyết khởi điểm (cấu hình được, không viết cứng)
- **Kênh VN (giờ Asia/Saigon):**
  - ngày thường: 11:30 và 19:30;
  - thứ Năm, thứ Sáu và cuối tuần: thêm khung 21:00.
  - Tối đa 3 video/ngày, cách nhau ít nhất 3 giờ.
- **Kênh EN (sau này, giờ America/New_York):** 16:00–19:00, ưu tiên thứ Năm và thứ Sáu.
- Sau 4 tuần, Analyst so lượt xem 48 giờ đầu theo khung giờ và đề xuất đổi khung. Giám đốc duyệt mới đổi.

## Phạm vi đợt này (bản nhỏ)
- Chỉ YouTube `publishAt` với 2 khung giờ cố định mỗi ngày (11:30 và 19:30 giờ VN), cộng hủy trước giờ đăng.
- Để sau: hẹn giờ Facebook, nút "Đổi giờ", khung 21:00, và để Analyst tự đề xuất đổi khung. Lý do: với Shorts,
  hook và tỉ lệ xem hết quyết định nhiều hơn giờ đăng, và vài chục video chưa đủ mẫu để kết luận về giờ.

## Thiết kế đầy đủ (bản nhỏ chỉ lấy phần YouTube)
- Dùng hẹn giờ có sẵn của nền tảng, không giữ hàng đợi riêng:
  - YouTube: `status.privacyStatus=private` cộng `status.publishAt` (RFC 3339).
  - Facebook Page: `published=false` cộng `scheduled_publish_time`, trong khoảng 10 phút đến 30 ngày.
  - X vẫn đăng bằng Web Intent: đúng giờ, Ops gửi link soạn sẵn kèm lời nhắc.
- Ops chọn khung giờ trống gần nhất sau khi Giám đốc duyệt gói, đúng giới hạn trên. Tin duyệt ghi rõ "Lên lúc
  19:30 thứ Năm (giờ VN)". Có nút "Đăng ngay" và nút "Đổi giờ".
- Cấu hình: `PUBLISH_SLOTS_VN="mon-wed:11:30,19:30;thu-sun:11:30,19:30,21:00"` và
  `PUBLISH_TIMEZONE_VN=Asia/Saigon`. Không đặt biến thì giữ hành vi hiện tại, tức đăng ngay.
- **Hủy:** lưu trữ thẻ trước giờ đăng thì Ops xóa video đã hẹn trên YouTube và Facebook. Thao tác phải ghi sổ.
- Không đổi luồng duyệt: Ops vẫn chỉ hẹn giờ sau khi Giám đốc bấm duyệt hoặc ủy quyền hợp lệ.

## Bước (TDD)
0. Trước khi code: chạy `ak-predict` soi thiết kế hẹn giờ và `ak-scenario` sinh ca biên (hủy sát giờ, đổi múi
   giờ, token hết hạn trước giờ đăng, video bị YouTube từ chối). Các ca biên quan trọng thành test ở bước 1–3.
   Thiết kế thử khung giờ bằng `ak-ab-test-setup` (cỡ mẫu tối thiểu trước khi kết luận).
1. Test chọn khung giờ: tính múi giờ, trần mỗi ngày, khoảng cách tối thiểu, đã qua giờ thì sang khung kế tiếp.
2. Test Publisher YouTube gửi `publishAt` và `private`. Test Facebook gửi `scheduled_publish_time`.
3. Test hủy trước giờ đăng thì có gọi xóa.
4. Chạy thật 1 video với khung giờ cách 20 phút, kiểm video tự lên đúng giờ.

## Kiểm tra
- Toàn bộ test Ops
- `check_repo`
- Review hai lớp theo `AGENTS.md`, vì thay đổi chạm luồng đăng

## Rủi ro và rollback
- Hẹn sai múi giờ: test bắt buộc kiểm giờ UTC trong payload gửi lên.
- Rollback: bỏ biến `PUBLISH_SLOTS_*` để quay về đăng ngay. Video đã hẹn thì xóa hoặc đổi trong YouTube Studio.

## Nhân viên AI thay đổi trên server
Publisher hẹn giờ qua YouTube `publishAt`; tin duyệt của Ops ghi giờ đăng.
