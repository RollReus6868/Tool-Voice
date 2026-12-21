## TTS Clone Studio 3.4.0

### Mới
- **📖 Từ điển phát âm:** dạy app đọc đúng tên riêng, từ khó một lần, dùng cho mọi giọng (Inworld, OmniVoice, VoxCPM2). Có thể đặt riêng theo ngôn ngữ, theo giọng, theo từ đứng trước/sau; nhập/xuất Excel. Sửa một chỗ: viết `[[cách đọc]]` ngay trong văn bản.
- **💎 VoxCPM2:** model chạy trên máy, miễn phí, **được dùng thương mại** (Apache-2.0), âm thanh 48 kHz, 30 ngôn ngữ (có Anh, Tây Ban Nha, Việt). Clone giọng và tạo giọng bằng lời mô tả. Dùng chung bộ máy đã cài của OmniVoice nên cài thêm chỉ khoảng 1 phút; model khoảng 5 GB tải ở lần đọc đầu; nên có card NVIDIA khoảng 8 GB VRAM.
- **🔁 Chỉ đọc lại dòng đã sửa:** sửa vài dòng trong Excel rồi chạy lại, app chỉ đọc lại những dòng đó (nhận ra cả khi đổi giọng, model, tốc độ, cách phát âm).
- **🩺 Tự kiểm tra âm thanh:** đánh dấu dòng có khoảng lặng dài, vỡ tiếng, quá ngắn/dài so với văn bản, to nhỏ khác thường. Tùy chọn **🔎 Whisper so lời đọc với văn bản** báo chỗ đọc thừa, thiếu chữ.
- **🎲 Đọc lại dòng chọn** và **⚠ Chọn dòng cần nghe lại**; nháy đúp vào dòng để nghe.
- **🎚 Cân âm lượng:** −14 (YouTube), −16, −19 LUFS. Mặc định tắt.
- **🎤 Cột giọng / ⚡ cột tốc độ** trong Excel: mỗi dòng một nhân vật.
- **⏸ `[pause 1.5s]`**, `[slow]…[/slow]`, `[fast]…[/fast]` trong văn bản và Excel, dùng được với mọi giọng.
- **🎲 Seed** cho OmniVoice và VoxCPM2: đọc lại ra đúng bản đã ưng (số seed ghi trong Nhật ký).
- **⏸ Khoảng nghỉ giữa câu** cho VoxCPM2 (cài riêng ở trang 💎 VoxCPM2, không ảnh hưởng OmniVoice).
- Khoảng nghỉ giữa câu: thêm mục **sang đoạn mới**, và nghe đúng bằng số giây đã đặt (trước đây dài hơn tới 0,2 giây).

### Mượt hơn
- File Excel lớn không còn làm đứng cửa sổ: đổi cột / tải lại / bấm Chạy với 3.000 dòng từ hơn 80 giây còn khoảng 0,2 giây.
- Gõ văn bản dài, nhật ký, trang Mức dùng và kiểu giao diện Youwee đều nhẹ hơn.

### Sửa lỗi
- Số STT và tiêu đề bảng khó đọc ở giao diện tối.
- Gộp các file khác định dạng âm thanh không còn sai tốc độ.

**Giấy phép model:** OmniVoice (phần model) là CC-BY-NC — chỉ dùng phi thương mại. Video có kiếm tiền nên dùng VoxCPM2 hoặc Inworld.

### Tải bản nào?
| Máy | File |
|---|---|
| Windows (khuyên dùng) | `TTSCloneStudio-3.4.0-windows-setup.exe` |
| Windows, không muốn cài | `TTSCloneStudio-3.4.0-windows-portable.exe` |

Bản 3.4.0 **chỉ có Windows**; máy Mac tiếp tục dùng 3.1.0. Windows đang dùng bản 2.1 trở lên thì không cần tải: app sẽ hiện nút **⬆ Có bản mới** và tự cài.
