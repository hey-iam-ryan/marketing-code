"""Tìm chuyện, kiểm chứng nguồn và gom tài nguyên có giấy phép (T030, plan 261110-2211 phase 02).

Gói này chạy thủ công trên máy Giám đốc (`python3 -m content stories`) và cũng được tool
MCP `find_trending_stories` của service `ops-mcp` gọi trong container Ops. Mọi nội dung lấy
từ Internet được coi là **dữ liệu**, được bọc trong khối dữ liệu khi gửi LLM và chỉ nhận
đầu ra JSON đúng schema.
"""
