# 🎙 TTS Clone Studio 3.4

Ứng dụng **Windows & macOS**: **clone giọng nói → đọc văn bản → xuất MP3 / MP4**, chạy lẻ hoặc hàng loạt từ file Excel.
Ba cách tạo giọng: **Inworld** (API chính thức, trả phí theo ký tự), **VoxCPM2** (miễn phí, chạy trên máy, dùng thương mại được, 30 ngôn ngữ) và **OmniVoice** (miễn phí, chạy trên máy, 600+ ngôn ngữ, **chỉ phi thương mại**). **Tự cập nhật** qua GitHub Releases.

---

## 0. Tải & cài (cách dễ nhất — không cần Python)

Vào mục **Releases** của kho GitHub này, tải file hợp với máy:

| Máy | File | Cách cài |
|---|---|---|
| Windows 10/11 (khuyên dùng) | `TTSCloneStudio-x.y.z-windows-setup.exe` | Nháy đúp → Next → Install. Không cần quyền quản trị |
| Windows, không muốn cài | `TTSCloneStudio-x.y.z-windows-portable.exe` | Chép vào thư mục bất kỳ, nháy đúp để chạy |
| Mac chip Apple (M1–M4) | `TTSCloneStudio-x.y.z-mac-arm64.zip` | Nháy đúp file zip → kéo **TTSCloneStudio** vào **Applications** |
| Mac chip Intel | `TTSCloneStudio-x.y.z-mac-x64.zip` | như trên |

- **Windows**: nếu SmartScreen báo *Windows protected your PC / Unknown publisher* → bấm **More info › Run anyway** (bình thường với phần mềm chưa mua chứng chỉ ký số).
- **macOS 13 trở lên.** Lần đầu mở, macOS chặn vì app chưa ký bằng Apple Developer ID:
  - macOS 14 trở xuống: **chuột phải vào app › Open › Open**.
  - macOS 15 trở lên: mở app 1 lần (bị chặn) → **System Settings › Privacy & Security** → kéo xuống bấm **Open Anyway**.
  - Hoặc mở Terminal và chạy: `xattr -dr com.apple.quarantine /Applications/TTSCloneStudio.app`
- Lần cập nhật sau, macOS có thể hỏi lại quyền đọc Keychain (nơi lưu API key) → bấm **Always Allow**.

### Tự cập nhật
App tự kiểm tra bản mới khi mở (và 6 giờ/lần). Có bản mới sẽ hiện nút cam **⬆ Có bản mới** trên thanh tiêu đề, hoặc vào trang **🔄 Cập nhật** → **Tải & cài bản mới**. App tự tải, kiểm tra mã SHA-256, đóng lại, cài và mở lại. Giọng, cài đặt và API key giữ nguyên.
Bản **cài đặt** được cài đè im lặng; bản **portable** được thay file; bản **Mac** được thay trong Applications (có hoàn tác nếu lỗi). Nhật ký cập nhật: trang Cập nhật › **📝 Nhật ký cập nhật**.

---

## 1. Chạy từ mã nguồn (cho người muốn tự build)

1. Cài **Python 3.12** từ https://www.python.org/downloads/ — khi cài **nhớ tích ô "Add python.exe to PATH"**.
2. Giải nén thư mục này ra một chỗ cố định (ví dụ `D:\TTS_Clone_Studio`).
3. Nháy đúp **`install.bat`** → chờ 1–3 phút (cần Internet).
   Xong sẽ có biểu tượng **TTS Clone Studio** ngoài Desktop.

> Nếu báo *"Không tìm thấy Python"* dù đã cài: vào **Settings › Apps › Advanced app settings › App execution aliases**, tắt 2 mục `python.exe` và `python3.exe`, rồi chạy lại `install.bat`.

**Mở ứng dụng:** nháy đúp `run.bat` hoặc biểu tượng ngoài Desktop.

### Muốn có 1 file .exe để mang sang máy khác?
Nháy đúp **`build_exe.bat`** → nhận `dist\TTSCloneStudio.exe` (không cần cài Python trên máy dùng).
Lần đầu mở, Windows SmartScreen có thể báo *Unknown publisher* → bấm **More info › Run anyway** (bình thường với phần mềm tự đóng gói).

---

## 2. Sử dụng

| Bước | Trang | Việc cần làm |
|---|---|---|
| 1 | 🌍 **OmniVoice** hoặc ⚙ **Cài đặt API** | Miễn phí: trang OmniVoice → **⬇ Cài đặt bộ máy** (một lần, vài GB). Inworld: dán API key → **🔌 Kiểm tra kết nối** → **💾 Lưu** |
| 2 | 🧬 **Clone giọng** | Chọn nhà cung cấp, chọn file giọng mẫu, đặt tên, tích xác nhận quyền → **Bắt đầu Clone**. Hoặc **☁ Duyệt giọng Inworld** (lọc, nghe thử, dùng ngay) / **🔄 Đồng bộ Inworld** / **🎨 Thiết kế giọng OmniVoice** (không cần file mẫu) |
| 3 | 🗣 **Đọc văn bản** | Chọn giọng, dán nội dung, chọn **MP3 / MP4 / Cả hai** → **🔊 Tạo giọng đọc** |
| – | 🎭 **Delivery (Inworld)** | Ổn định / Cân bằng / Sáng tạo, ✨ khử nhiễu, 💬 chỉ dẫn phong cách (model inworld-tts-2). Model mặc định: `inworld-tts-2-flash` |
| – | 🌍 **OmniVoice** | Cài/gỡ bộ máy, 🎨 thiết kế giọng (giới tính, độ tuổi, cao độ, thì thầm, giọng tiếng Anh, phương ngữ Trung), 🎛 thông số (số bước, CFG, khử nhiễu, ép thời lượng, đọc số thành chữ…), ⏸ khoảng nghỉ giữa câu (số giây nghỉ riêng cho dấu phẩy, chấm phẩy, dấu chấm, ba chấm). Ở trang Đọc văn bản có **➕ Chèn tiếng động** (`[laughter]`, `[sigh]`…) |
| – | 💎 **VoxCPM2** | Cài thêm vào bộ máy chung, số bước / CFG / seed, 🎨 tạo giọng bằng lời mô tả tiếng Anh |
| – | 📖 **Từ điển phát âm** | Nút ở trang Đọc văn bản và Hàng loạt: từ gốc → cách đọc, theo ngôn ngữ / giọng / từ đứng cạnh; nhập, xuất Excel |
| 4 | 📊 **Hàng loạt Excel** | Chọn file `.xlsx`, chọn cột nội dung và cột tên file → **🚀 Chạy hàng loạt**. Nhiều file: **➕ Thêm vào hàng chờ** từng file rồi **▶ Chạy hàng chờ** |
| – | 📈 **Mức dùng** | Trang riêng giống trang Usage của Inworld (24 giờ/7/30/90 ngày, theo model, biểu đồ, bảng). Bấm 🔄 **Đồng bộ với Inworld**, chép số dư ở Billing và số ký tự ở Usage → app lấy làm mốc và tự cộng các lần đọc sau đó |
| – | 🎬 **Video MP4** | Chọn ảnh nền, màu nền, khung hình (16:9, 9:16 Shorts/TikTok, 1:1) |
| – | 🎨 **Giao diện** | Cài đặt API › Giao diện: **Cổ điển** hoặc **Youwee** (kính mờ, 6 chủ đề màu); nút Sáng/Tối ở góc trên phải |

### File Excel
Dòng đầu là tiêu đề. Ví dụ (bấm **📥 Tạo file Excel mẫu** để có sẵn):

| filename | text | voice (tuỳ chọn) | speed (tuỳ chọn) |
|---|---|---|---|
| 0001 | Xin chào, [pause 1s] đây là dòng thứ nhất. | | |
| 0002 | Đây là dòng thứ hai. | Giọng nam MC | 0.95 |

- Cột tên file có thể để **🔢 Tự đánh số** (0001, 0002…). Tên trùng sẽ tự thêm `_2`, `_3`.
- **🔢 Chỉ chạy STT**: gõ `1-10, 15, 20-` để chỉ chạy các dòng có số thứ tự đó (cột STT trong bảng); để trống = chạy tất cả.
- **🎤 Cột giọng / ⚡ Tốc độ**: ghi tên giọng đúng như trong Thư viện (không phân biệt hoa thường) hoặc Voice ID; ô trống = giọng chọn trong app. Tên không có trong Thư viện → app báo dòng nào sai trước khi chạy.
- **Bỏ qua dòng đã có file**: chạy tiếp từ chỗ dừng mà không tốn phí tạo lại. **🔁 Đọc lại dòng đã sửa** (mặc định bật): dòng đã đổi chữ, giọng, model, tốc độ hoặc cách phát âm vẫn được đọc lại. Dấu nhận biết nằm trong chính file (thẻ ID3 `TTS_SOURCE`); file tạo bằng bản cũ hơn 3.4 không có dấu nên vẫn bị bỏ qua.
- **🎲 Đọc lại dòng chọn**: tạo lại các dòng đang chọn trong bảng; OmniVoice/VoxCPM2 đọc ra bản khác.
- **🩺 Kiểm tra âm thanh**: tìm khoảng lặng dài, vỡ tiếng, file quá ngắn/dài so với văn bản, to nhỏ khác thường → dòng hiện **⚠ Nghe lại**. **🔎 Whisper so lời đọc với văn bản**: báo chỗ đọc thừa/thiếu chữ (cần bộ máy trên máy; chỉ là gợi ý).
- **🎚 Cân âm lượng**: đo cả file rồi tăng/giảm đều về −14 / −16 / −19 LUFS, độ dài không đổi. Mặc định tắt.
- **Thẻ trong văn bản** (mọi giọng): `[pause 1.5s]`, `[pause 500ms]`, `[slow]…[/slow]`, `[fast]…[/fast]`, `[[đọc đúng như thế này]]`.
- **Gộp tất cả thành 1 file**: tạo thêm `TenExcel_GOP.mp3/.mp4` theo thứ tự dòng.
- **Số luồng**: 2–3 là an toàn; cao quá dễ bị nhà cung cấp giới hạn tốc độ. Với OmniVoice máy đọc lần lượt từng dòng, nhiều luồng không nhanh hơn.
- **🔁 Chạy lại dòng lỗi**: chỉ chạy lại các dòng lỗi.
- **⏱ Ghi mốc thời gian từng từ vào MP3** (mặc định bật, 3.3): mỗi MP3 mang theo lúc từng từ được đọc để **CapCut Draft Studio 0.6.3+** cho đồ họa chữ hiện đúng lúc giọng nói tới. Inworld trả sẵn (không thêm phí); OmniVoice dùng Whisper nghe lại file (chậm thêm vài giây mỗi file, lần đầu tải ~1,6 GB). Mốc nằm trong file MP3 (thẻ ID3 `WORD_TIMINGS`), âm thanh không đổi — chép MP3 đi đâu cũng mang theo. Dòng có mốc hiện dấu ⏱ trong bảng kết quả.
- **📋 Hàng chờ nhiều file Excel**: chọn file + giọng + thư mục lưu rồi bấm **➕ Thêm vào hàng chờ**; lặp lại cho file khác. Mỗi file giữ nguyên cài đặt lúc thêm (sheet, cột, STT, giọng, model, tốc độ, tùy chọn giọng, định dạng, video, số luồng, gộp, thư mục). **▶ Chạy hàng chờ** chạy lần lượt từng file; **⏹ Dừng** dừng cả hàng chờ. Có ⬆ ⬇ đổi thứ tự, 🗑 xoá, 📂 mở thư mục của từng file. Chạy lại hàng chờ với **Bỏ qua dòng đã có file** để chỉ làm nốt các dòng còn thiếu.

### Giọng mẫu để clone
| | Inworld | OmniVoice |
|---|---|---|
| Định dạng | WAV, MP3 | WAV, MP3, M4A, FLAC, OGG |
| Độ dài | 5–30 giây (tốt nhất 10–30) | tốt nhất 3–10 giây |
| Lưu ý | Giọng nằm trên tài khoản Inworld | Nên nhập đúng lời thoại của mẫu (hoặc **📝 Tự chép lời**). Mẫu phải kết thúc ở chỗ nghỉ — mẫu bị cắt giữa từ thì app tự cắt về chỗ nghỉ gần nhất và chép lại lời. Giọng chỉ nằm trên máy này |

Mẫu tốt: 1 người nói, rõ, không nhạc nền, không vang. Chỉ clone giọng của bạn hoặc giọng đã được người nói cho phép.

---

### OmniVoice (miễn phí, chạy trên máy)
- **Cài**: trang 🌍 OmniVoice → **⬇ Cài đặt bộ máy**. App tải trình cài `uv` (từ PyPI, kiểm mã SHA-256), một Python riêng, PyTorch và OmniVoice vào `…/TTSCloneStudio/omni/`. Cần khoảng 8 GB trống (CPU / Mac) hoặc 14 GB (GPU NVIDIA), 5–30 phút tùy mạng. Lần đọc đầu tiên tải thêm model từ HuggingFace.
- **Phần cứng**: card NVIDIA → bản CUDA 12.8 (nhanh); Mac chip Apple → GPU của máy; còn lại → CPU (chậm). Mac chip Intel không hỗ trợ.
- **Gỡ**: nút **🗑 Gỡ** xóa bộ máy và model, giữ lại các giọng đã lưu. Gỡ cài đặt app trên Windows cũng xóa bộ máy.
- **Khoảng nghỉ giữa câu**: model tự đọc liền các câu ngắn. Bật **⏸ Khoảng nghỉ giữa câu** ở trang OmniVoice: app đọc từng cụm và chèn đúng số giây lặng đã đặt sau mỗi dấu câu nằm giữa đoạn (cuối đoạn không thêm). Đặt 0 cho dấu nào thì không ngắt ở dấu đó. Không áp dụng khi đã đặt Thời lượng.
- **Model khác**: ô **Model** ở trang Đọc văn bản nhận tên kho HuggingFace hoặc đường dẫn thư mục checkpoint trên máy.
- OmniVoice do nhóm k2-fsa (Xiaomi) phát triển: mã nguồn Apache-2.0 nhưng **model (trọng số) theo CC-BY-NC — phi thương mại**: https://github.com/k2-fsa/OmniVoice — phần huấn luyện/đánh giá model của dự án không nằm trong app này.


### VoxCPM2 (miễn phí, chạy trên máy, dùng thương mại được)
- **Cài**: trang 💎 VoxCPM2 → **⬇ Cài đặt VoxCPM2**. Đã có bộ máy OmniVoice thì chỉ thêm vài thư viện nhỏ (khoảng 1 phút, không đổi phiên bản thư viện nào của OmniVoice); chưa có thì app cài bộ máy chung trước. Model khoảng 5 GB tải ở lần đọc đầu.
- **Máy**: nên có card NVIDIA khoảng 8 GB VRAM. App chỉ giữ một model trong bộ nhớ, đổi giữa OmniVoice và VoxCPM2 phải nạp lại; chạy hàng loạt thì các dòng cùng model được đọc liền nhau.
- **⏸ Khoảng nghỉ giữa câu**: thẻ riêng ở trang VoxCPM2 (số giây riêng, độc lập với OmniVoice), cách dùng như bên OmniVoice.
- **Clone**: có lời thoại mẫu → giống nhất; để trống → chỉ mượn chất giọng, có thể thêm phong cách bằng tiếng Anh.
- **Gỡ**: **🗑 Gỡ** ở trang VoxCPM2 chỉ xóa VoxCPM2; gỡ bộ máy ở trang OmniVoice xóa cả hai.
- VoxCPM2 do OpenBMB phát triển, Apache-2.0: https://github.com/OpenBMB/VoxCPM

---

## 3. Dữ liệu & bảo mật

- API key lưu trong **Windows Credential Manager** / **macOS Keychain** (không ghi ra file). Có thể dùng biến môi trường `INWORLD_API_KEY`.
- Danh sách giọng, cài đặt, nhật ký: Windows `%APPDATA%\TTSCloneStudio\`, macOS `~/Library/Application Support/TTSCloneStudio/` (nút **📁 Mở thư mục dữ liệu** trong app).
- ffmpeg được cài sẵn qua gói `imageio-ffmpeg` — không cần tự cài. Nếu muốn dùng ffmpeg riêng, đặt `ffmpeg.exe` cạnh ứng dụng.

## 4. Gặp lỗi?

| Hiện tượng | Cách xử lý |
|---|---|
| `API key sai…(HTTP 401/403)` | Kiểm tra lại key ở trang Cài đặt |
| `HTTP 429` | Giảm số luồng; app tự thử lại 4 lần |
| Cài OmniVoice thất bại | Xem ô Nhật ký: thường do mạng hoặc thiếu dung lượng. Bấm Cài lại; thử chọn Phần cứng **Chỉ CPU** nếu bản GPU lỗi |
| `Không tải được model từ HuggingFace` | Kiểm tra mạng rồi đọc lại; model chỉ tải một lần |
| OmniVoice đọc thêm một tiếng lạ (ví dụ "ten de") ở đầu mỗi câu/cụm | File mẫu bị cắt giữa lúc đang nói. Tạo lại giọng ở trang Clone (để trống lời thoại mẫu) — từ 3.1.1 app tự cắt về chỗ nghỉ |
| Dòng hiện **⚠ Nghe lại** | Chỉ là gợi ý: nháy đúp để nghe; nếu đúng là lỗi thì bấm **🎲 Đọc lại dòng chọn** |
| Từ điển không có tác dụng | Mục đặt riêng một ngôn ngữ chỉ dùng khi giọng có đúng ngôn ngữ đó; giọng để “Tự động” thì đặt mục là **Mọi ngôn ngữ** |
| `Hết bộ nhớ GPU/RAM` | Đóng bớt chương trình, giảm **Mỗi đoạn (s)** ở trang OmniVoice, dùng mẫu giọng 3–10 giây |
| OmniVoice đọc rất chậm | Máy đang chạy bằng CPU. Cần card NVIDIA (hoặc Mac chip Apple) để nhanh |
| Không mở được app | Xem `TTSCloneStudio_crash.log` cạnh ứng dụng hoặc `%APPDATA%\TTSCloneStudio\app.log` |
| `install.bat` lỗi | Gửi file `install_log.txt` cho người hỗ trợ |

## 5. Cho người phát triển

```
launcher.py   điểm khởi động, bắt lỗi khởi động       app_info.py  PHIÊN BẢN + kho GitHub (sửa ở đây)
main.py       giao diện (PyQt6, 10 trang)             theme.py     2 kiểu giao diện (Cổ điển, Youwee) × sáng/tối
widgets.py    thành phần UI + biểu đồ mức dùng        dialogs.py   hộp thoại thêm/lấy giọng, đồng bộ Inworld
providers.py  Inworld (API) + OmniVoice, VoxCPM2    workers.py   luồng chạy nền, batch
omni.py       OmniVoice: cài bộ máy (uv), tiến trình nền, giọng trên đĩa     engine/omni_server.py  bộ máy, chạy bằng Python của môi trường OmniVoice
media.py      ffmpeg: ghép audio, MP4                 storage.py   cấu hình, thư viện giọng, keyring
updater.py    tự cập nhật qua GitHub Releases         selfcheck.py tự kiểm tra app đã đóng gói (CI)
speech.py     từ điển phát âm, thẻ [pause]/[slow], so lời đọc     quality.py   cân âm lượng, kiểm tra âm thanh
excel_io.py   đọc Excel một lần, cột giọng/tốc độ     vox_page.py  trang VoxCPM2     engine/vox_engine.py  VoxCPM2 trong bộ máy
timings.py    mốc từng từ + dấu nhận biết trong MP3/MP4
usage.py      bảng giá, lịch sử theo giờ (UTC), đồng bộ số liệu Billing/Usage của Inworld
installer/    Inno Setup (.iss) cho bộ cài Windows    tools/       kiểm tra tĩnh + chạy tự kiểm tra CI
tests/        kiểm thử (unittest, GUI, cập nhật)      .github/workflows/build.yml  build & phát hành
```

Chạy kiểm thử: `python self_test.py`, `python -m unittest discover -s tests -v`,
`QT_QPA_PLATFORM=offscreen python tests/smoke_gui.py -`, `… tests/update_gui_test.py`, `python tools/check_repo.py`.

### Phát hành bản mới
1. Sửa `APP_VERSION` trong `app_info.py` (ví dụ `2.1.1`) và viết `RELEASE_NOTES.md` (phải nhắc số phiên bản).
2. `git commit` + `git push` → GitHub Actions tự build & kiểm thử trên Windows + 2 loại Mac.
3. Khi build xanh: **Actions › Build & Release › Run workflow › tick “publish” › Run**
   (hoặc đẩy tag `v2.1.1`). Workflow tạo Release với đủ 4 file + `SHA256SUMS.txt`.
4. Máy người dùng tự thấy bản mới. Kho GitHub phải để **Public** thì app mới đọc được Releases.

Workflow kiểm tra trên máy thật: chạy toàn bộ kiểm thử trên cả 3 hệ điều hành; đóng gói; mở app đã đóng gói ở chế độ
tự kiểm tra (vẽ đủ 10 trang ở cả 2 kiểu giao diện, chạy ffmpeg đi kèm tạo MP4, keyring, chứng chỉ HTTPS); cài im lặng bộ cài → tự kiểm tra →
gỡ cài đặt; chạy thật script cập nhật (thay file portable trong thư mục tên tiếng Việt, cài đè bằng setup.exe, thay
.app trên Mac rồi xác minh chữ ký); kiểm tra kiến trúc arm64/x86_64 và chữ ký `codesign --verify --strict`.
