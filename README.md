<p align="center"><img src="assets/logo.svg" width="128" alt="ReviewTrans Studio"></p>

# ReviewTrans Studio

Công cụ dịch, lồng tiếng và chèn phụ đề tự động cho video review phim, với giao diện kiểu phần mềm dựng video.

Đây là kho mã nguồn độc lập [ReviewTrans_STDIO](https://github.com/imthoai2k4/ReviewTrans_STDIO),
khởi tạo từ bản ReviewTrans hiện có cùng các thay đổi cục bộ. Dự án gốc:
[dominhhieu1405/ReviewTrans](https://github.com/dominhhieu1405/ReviewTrans).

## Tính năng

- **Project nhiều video**: mỗi project (một bộ phim) chứa nhiều video xếp theo thứ tự tập, dùng chung
  **ngữ cảnh**: tóm tắt cốt truyện, nhân vật + cách xưng hô, thuật ngữ. Sau mỗi video, LLM tự bổ sung ngữ cảnh.
  Mục nào đã “khoá” sẽ không bị ghi đè.
- **Editor**: bảng câu thoại (sửa trực tiếp, tách/gộp/khoá câu), khung phát libmpv (tự chuyển sang Qt Multimedia
  nếu chưa có libmpv), inspector, timeline nhiều track (layer, phụ đề, lồng tiếng, âm gốc, nhạc nền, video).
- **API dịch và lồng tiếng**: quản lý chung trên một trang. Dịch qua API kiểu OpenAI
  (OpenAI, DeepSeek, OpenRouter, LM Studio…), API kiểu Gemini, Anthropic Claude. Hỗ trợ nhiều key xoay vòng.
- **Lồng tiếng**: vBee, API kiểu OpenAI `/v1/audio/speech`, Custom API. Có thể đặt giọng riêng
  cho từng nhân vật hoặc từng câu. Sửa câu nào chỉ tạo lại lồng tiếng câu đó.
  Số luồng mặc định là `0` (gửi tuần tự); ô số luồng trong từng API để trống sẽ dùng giá trị trong Cài đặt.
- **Bật/tắt** phụ đề, lồng tiếng, âm gốc, nhạc nền, từng layer.
- **Âm thanh gốc**: chỉnh cố định 0–200% cho toàn bộ video, hoặc tự giảm theo TTS với thời gian giảm/tăng dần;
  mặc định giữ ở 20% cả trong khoảng nghỉ giữa các câu. Đổi âm lượng chỉ cần trộn lại, không tạo lại TTS.
- **Style phụ đề**: font, cỡ, màu chữ, viền, bóng, hộp nền, vị trí, lề, số ký tự mỗi dòng. Chỉnh, lưu và áp preset ngay trong Editor.
- **Layer**: ảnh (logo), chữ, vùng che (làm mờ / pixel hoá / tô màu) để che chữ cứng của video gốc.
  Kéo thả trên khung phát và trên timeline.
- **Hàng đợi**: chạy hàng loạt Nhận dạng → Dịch → Cập nhật ngữ cảnh → Lồng tiếng → Trộn âm → Xuất video.
- **TTS** trên thanh bên cho phép dùng Piper ngay cả khi chưa mở project. Nhập văn bản
  hoặc kéo tệp TXT vào trang, chọn giọng, tốc độ và khoảng nghỉ. **Nghe thử** đọc phần bôi đen
  hoặc hai câu đầu. Chọn **Tạo giọng nói** rồi **Lưu âm thanh** để xuất WAV hoặc MP3 (cần FFmpeg).
  Các câu đã tạo được dùng lại trong phiên. Hãy lưu bản đọc trước khi thoát.
- **ASR tiếng Trung**: Paraformer-zh + FSMN-VAD + CT-Punc + CAM++, chia SRT theo timestamp từ, khoảng nghỉ và bằng chứng đổi giọng.
  App chỉ dùng Paraformer cho tiếng Trung/Anh; ngôn ngữ khác có thể nhập SRT.
  Xem [cài đặt và giới hạn](docs/asr-paraformer.md).
- **Tăng tốc phần cứng**: xuất video bằng GPU (NVIDIA NVENC, AMD AMF, Intel Quick Sync, Media Foundation), tự dò và
  chạy thử trước khi dùng, lỗi thì tự chuyển về CPU. Nhận dạng giọng nói bằng GPU qua PyTorch CUDA (NVIDIA).
- Trang riêng cho **Providers**, **Tài nguyên** (tải ffmpeg, bộ Paraformer, libmpv),
  **Công cụ** (ghép video), **Cài đặt**.

Các bản đóng gói của kho này sẽ được đăng tại
[Releases](https://github.com/imthoai2k4/ReviewTrans_STDIO/releases).
GitHub Actions chạy kiểm thử cho mỗi thay đổi trên `main` và pull request.

📖 **[Hướng dẫn sử dụng đầy đủ (có ảnh minh hoạ)](docs/huong-dan-su-dung.md)**

## Cài đặt sau khi clone trên Windows x64

1. Cài Git và [Python 64-bit](https://www.python.org/downloads/windows/) từ 3.11 trở lên.
   Khuyến nghị Python 3.11 như môi trường kiểm thử của dự án. Chọn **Add Python to PATH** khi cài.
2. Chạy `git clone https://github.com/imthoai2k4/ReviewTrans_STDIO.git` và mở thư mục `ReviewTrans_STDIO`.
3. Nhấp đúp **`setup.cmd`**. Script tạo hoặc dùng lại `.venv`, cài thư viện và kiểm tra các thành phần của app.
   Có thể chạy lại sau khi cập nhật mã nguồn. Nếu `.venv` bị hỏng, script dừng để bạn đổi tên thư mục cũ.
4. Khi cài xong, nhấp đúp **`run.vbs`** để mở app. Dùng `run.cmd` nếu muốn xem thông báo trong cửa sổ dòng lệnh.

Khi chạy bằng PowerShell, dùng `.\setup.cmd --no-pause` để tự thoát sau khi kiểm tra.
Báo cáo kiểm tra nằm trong `.venv\setup-check.json`. Các công cụ và model được cài riêng trong **Tài nguyên**.

Piper dùng bộ chạy riêng cho Windows x64. App ưu tiên bản đi kèm, tự khôi phục từ ZIP
đã lưu hoặc tải bản dự phòng từ Hugging Face khi thiếu. Bạn cũng có thể chọn
**Tài nguyên → Cài bộ chạy Piper**. Để tự tạo bản đi kèm từ mã nguồn, chạy
`.venv\Scripts\python scripts\prepare_piper.py`.

App tự tải giọng Piper đang chọn và bộ nhận dạng khi cần từ
[hoangthoai04/ReviewTrans-models](https://huggingface.co/hoangthoai04/ReviewTrans-models),
kiểm tra SHA-256 và lưu để dùng offline. Kho đang **private**: trên máy mới, vào
**Tài nguyên → Kho model → Kết nối** bằng token có quyền đọc kho, hoặc dùng phiên `hf auth login`
đã lưu. Giọng và bộ nhận dạng đã tải không cần đăng nhập hay kết nối mạng ở các lần dùng sau.
Xem [cơ chế tải model, đường dẫn và cài máy mới](docs/model-downloads.md).

Lần đầu mở, vào **Tài nguyên** để tải FFmpeg + FFprobe cho video và xuất MP3.
Cài thêm Paraformer nếu cần nhận dạng tiếng Trung. libmpv là tuỳ chọn cho trình phát.
Bản chạy từ mã nguồn dùng thư mục `data/` ngay trong thư mục dự án, kể cả khi mở từ terminal ở vị trí khác:

```
data/settings.json        cấu hình, provider và danh sách project
data/bin/                 FFmpeg, FFprobe, libmpv
data/models/              bộ FunASR
data/funasr-runtime/      môi trường PyTorch/FunASR riêng, cài trong Tài nguyên
data/fonts/               font bổ sung
data/tmp/                 file tải và giải nén tạm, âm thanh thử
data/projects/            nơi tạo project mặc định (gồm cache và lồng tiếng)
```

Đây là dữ liệu mới, không tự nhập cấu hình, model hay project từ `~/.video_translation_studio`.
Có thể đổi vị trí bằng biến môi trường `REVIEWTRANS_DATA_DIR` trước khi mở app.
Bản portable dùng `data/` cạnh file exe; bản cài đặt vẫn dùng thư mục dữ liệu người dùng.

## Cấu trúc

```
main.py                   điểm khởi chạy
reviewtrans/core/         mô hình dữ liệu, provider, pipeline (không phụ thuộc widget)
reviewtrans/ui/           giao diện PyQt6 (player, timeline, các trang)
tests/                    pytest (có test render thật bằng ffmpeg)
legacy/                   mã nguồn bản cũ, chỉ để tham khảo
```

Dữ liệu một project nằm trong thư mục của nó (`project.json`, `context.json`, `videos/<id>/…`, `output/`),
có thể sao chép hoặc sao lưu nguyên thư mục.

## Test

```bash
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
```
