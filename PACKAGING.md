# Đóng gói ReviewTrans Studio

Kết quả build nằm trong `release/`:

| File | Dùng khi |
|---|---|
| `ReviewTrans-<phiên bản>-setup.exe` | Cài đặt bình thường (không cần quyền admin, cài vào `%LOCALAPPDATA%\Programs\ReviewTrans`, có shortcut và gỡ cài đặt) |
| `ReviewTrans-<phiên bản>-portable.zip` | Giải nén là chạy; mọi dữ liệu (cài đặt, project, model) lưu trong `data\` cạnh `ReviewTrans.exe` |

Cả hai được tạo từ cùng một bản PyInstaller dạng thư mục (`dist\ReviewTrans\`), không dùng dạng 1 file exe
(khởi động chậm vì phải giải nén vài trăm MB mỗi lần, dễ bị antivirus báo nhầm).

## Build trên máy

```bat
build.cmd
build.cmd --version 2.1.0
build.cmd --no-libmpv --skip-installer
```

Cần Python 3.10+ trong PATH. Muốn có installer thì cài [Inno Setup 6](https://jrsoftware.org/isdl.php);
thiếu Inno Setup thì script vẫn tạo zip portable và bỏ qua installer.

`build.cmd` tự tạo venv `.venv_build`, cài thư viện rồi gọi `scripts\build.py`, lần lượt:

1. **tools**: gom ffmpeg, ffprobe và libmpv vào `build\tools\`. Ưu tiên lấy từ `bin\` của repo
   hoặc thư mục công cụ của bản mã nguồn (`data\bin`, có thể đổi bằng `REVIEWTRANS_DATA_DIR`), không có mới tải về.
2. **app**: PyInstaller theo `build.spec` → `dist\ReviewTrans\`.
3. **check**: chạy `ReviewTrans.exe --self-check` trong môi trường sạch (PATH tối thiểu, thư mục người dùng tạm)
   để chắc bản đóng gói đủ thư viện và công cụ.
4. **zip**: nén bản portable (thêm `portable.txt`).
5. **installer**: Inno Setup theo `installer\ReviewTrans.iss`.

Có thể chạy riêng từng bước: `python scripts\build.py tools|app|check|zip|installer`.

### Paraformer-zh / FunASR

`build.spec` đóng gói `scripts/funasr_worker.py` và `requirements-asr.txt` dưới dạng dữ liệu.
PyTorch/FunASR không được nhập vào tiến trình giao diện và không gộp vào exe.
Trang Tài nguyên tải Python độc lập và cài PyTorch CPU/CUDA tại `data/funasr-runtime/`
rồi tải bốn model (gồm CAM++ để căn ranh giới lời thoại). Không cần Python hoặc CUDA Toolkit cài sẵn trên máy Windows;
chạy NVIDIA vẫn cần driver tương thích.

Để tạo một ZIP portable kèm Python, PyTorch/FunASR và đủ model:

```bat
build.cmd --bundle-asr --skip-installer
```

Cần cài bộ ASR trong Tài nguyên trước khi build. Gói tạo ra có tên
`ReviewTrans-<phiên bản>-asr-cuda-portable.zip` hoặc `-asr-cpu-portable.zip`.
Giải nén nguyên thư mục rồi chạy `ReviewTrans.exe`; `asr-runtime/` và `asr-models/`
nằm cạnh exe, dữ liệu/cache mới vào `data/`. Không sao chép settings/API key hay
project của máy build. Môi trường venv cũ tham chiếu Python trên ổ C không được
đưa vào ZIP. Bước tự kiểm tra chạy Python đi kèm với PATH tối thiểu và xác nhận model.
Xem [hướng dẫn ASR](docs/asr-paraformer.md) về CUDA, đường dẫn và cách chọn engine.

## Build và phát hành tự động trên GitHub

Workflow `.github/workflows/build.yml` chạy kiểm thử trên Windows khi push vào `main`,
mở/cập nhật pull request hoặc bấm **Run workflow** trong tab Actions.
Workflow chưa đóng gói hay tạo release tự động. Trọng số nằm trên Hugging Face;
app tự tải phiên bản đã khóa khi cần và giữ lại trong thư mục dữ liệu để dùng offline.

Build cục bộ dùng các lệnh ở trên và không cần token Hugging Face hoặc file model giọng.
Script build chuẩn bị bộ chạy Python/Piper, sao chép worker và giữ đủ dữ liệu eSpeak,
đồng thời loại các giọng ONNX khỏi bộ cài. Catalog `reviewtrans/model_assets.json`
được đóng gói dưới dạng dữ liệu. Bước self-check `piper` kiểm tra bộ chạy và catalog,
không tải model. Có thể kiểm tra giọng thật bằng
`ReviewTrans.exe --self-check voice-check.json piper-voice` sau khi kết nối Hugging Face.

Trên máy nhận, vào **Tài nguyên → Kho model** để kết nối bằng token có quyền đọc kho private,
nếu máy đó chưa có phiên `hf auth login`. Token được lưu trong kho thông tin đăng nhập
Hugging Face của người dùng, tách khỏi settings và bản phát hành.
Xem [hướng dẫn model](docs/model-downloads.md).

Nơi phát hành của kho mới: https://github.com/imthoai2k4/ReviewTrans_STDIO/releases

> File cài đặt nằm ở mục **Releases** (cột phải trang repo), không phải **Packages**: Packages của GitHub dành cho
> gói npm/Docker/Maven… nên không dùng cho file `.exe`/`.zip`.

## Chế độ portable

App chạy ở chế độ portable khi có file `portable.txt` cạnh `ReviewTrans.exe` (bản zip có sẵn file này).
Xoá file đó để app dùng thư mục người dùng như bản cài đặt.
