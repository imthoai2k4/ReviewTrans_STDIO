# Tự tải model và dùng offline

ReviewTrans_STDIO dùng kho [hoangthoai04/ReviewTrans-models](https://huggingface.co/hoangthoai04/ReviewTrans-models).
Kho hiện là **private**. Mỗi máy cần quyền đọc kho khi tải model lần đầu; model đã tải
không phụ thuộc kết nối mạng hoặc token còn hiệu lực để tiếp tục chạy.

## Cài trên máy mới

1. Cài hoặc giải nén nguyên bản ReviewTrans mới, rồi mở app. Bản đóng gói đã kèm Python/Piper.
2. Nếu máy chưa đăng nhập Hugging Face, vào **Tài nguyên → Kho model**,
   nhập token có quyền đọc kho và bấm **Kết nối**. Có thể dùng token chỉ được cấp quyền đọc
   repo này. Phiên đăng nhập bằng `hf auth login` và biến `HF_TOKEN` cũng được hỗ trợ.
3. Khi mở app hoặc lồng tiếng, nếu thiếu bộ chạy Piper trên Windows x64, app tìm ZIP đã lưu,
   rồi tải từ kho riêng nếu cần. Bạn cũng có thể bấm **Tài nguyên → Cài bộ chạy Piper**.
   App chuẩn bị giọng Piper mặc định khi mở. Khi chọn giọng khác để đọc, app tự tải giọng đó
   nếu chưa có. Mỗi giọng khoảng 63,5 MB; không tải cả ba giọng cùng lúc.
4. Khi chạy nhận dạng lần đầu, app tự chuẩn bị bộ chạy FunASR CPU/CUDA phù hợp
   và bốn model nhận dạng. Có thể cài trước trong **Tài nguyên → Paraformer-zh**.
5. Sau khi tải xong, Piper và nhận dạng dùng dữ liệu cục bộ khi mở lại app.
   Chức năng dịch hoặc TTS qua các nhà cung cấp API vẫn cần kết nối đến dịch vụ tương ứng.

Hugging Face yêu cầu tài khoản/token được cấp quyền truy cập kho private. Token của
người sở hữu không được tích hợp trong app. Token kết nối được lưu qua cơ chế đăng nhập
Hugging Face trên từng máy, không nằm trong `settings.json` hoặc bộ cài.

## Dữ liệu được lưu ở đâu

| Bản chạy | Thư mục dữ liệu |
|---|---|
| Mã nguồn | `data/` trong checkout |
| Portable | `data/` cạnh `ReviewTrans.exe` |
| Installer | `%USERPROFILE%\.video_translation_studio\` |

Trong thư mục dữ liệu:

```text
models/piper/           trọng số và cấu hình giọng đã tải
models/funasr/          Paraformer-zh, FSMN-VAD, CT-Punc, CAM++
models/.state/          kết quả xác minh file cục bộ
models/.locks/          khóa để các tác vụ/phiên app dùng chung an toàn
piper-runtime/          ZIP dự phòng và bộ chạy Piper đã khôi phục (khi cần)
funasr-runtime/        Python, PyTorch và FunASR khi cài theo nhu cầu
```

Có thể đặt `REVIEWTRANS_DATA_DIR` để chuyển thư mục dữ liệu sang ổ khác.
Bản portable có thể mang nguyên thư mục `data/` cùng app sang máy khác để dùng model offline.
Bộ chạy CUDA vẫn cần driver NVIDIA tương thích trên máy nhận.

## Mất mạng, tải dở và kiểm tra file

- App dùng catalog đóng gói và commit đã khóa, không kiểm tra bản mới trên mạng mỗi lần khởi động.
- File đã xác minh và không thay đổi được dùng ngay, không tải lại hoặc đọc lại toàn bộ trọng số.
- Model cục bộ cũ hoặc model đi kèm được kiểm tra SHA-256 trước lần sử dụng đầu tiên.
- File `.part` giữ tiến độ tải. Khi bấm tải lại, app yêu cầu tải tiếp; nếu máy chủ không hỗ trợ,
  app tải lại file đó từ đầu. File chính chỉ được thay sau khi đủ kích thước và đúng checksum.
- Mỗi nhóm model có khóa file, tránh hai tác vụ hoặc hai phiên app ghi cùng file tải dở.
- Trong **Tài nguyên**, có thể **Tải / kiểm tra giọng** hoặc bấm **Dừng**.
  Dừng nhận dạng/lồng tiếng cũng ngừng chờ tải model; lần sau có thể tải tiếp.
- `HF_HUB_OFFLINE=1` buộc không tải mạng. Nếu còn thiếu model, app thông báo cần tải một lần.

## Dành cho người phát triển

Phiên bản hiện tại dùng commit:

```text
e40c82304d38978e32c6448a658d70ff119d9f4f  (models-v1)
```

`reviewtrans/model_assets.json` chứa danh sách file, kích thước và SHA-256.
`reviewtrans/core/model_cache.py` quản lý tải/xác minh/cache dùng chung cho Piper và FunASR.
Worker nhận dạng chỉ nạp model cục bộ, không tự tải từ nhánh `main` của kho upstream.
Khi phát hành bộ model mới, cập nhật cả catalog và commit trong app sau khi kiểm thử.

Có thể tải trước từ bản mã nguồn:

```powershell
.venv\Scripts\python -m reviewtrans.core.model_cache piper --voice ngochuyennew
.venv\Scripts\python -m reviewtrans.core.model_cache funasr
```

### Bản dự phòng Piper Windows x64

Gói [piper-win-x64-1.8.0.zip](https://huggingface.co/hoangthoai04/ReviewTrans-models/blob/ec7bd1aabb50e537fa3968435143957e3ba216cf/runtimes/piper-win-x64-1.8.0.zip)
chứa Python 3.11, thư viện Piper, ONNX Runtime, dữ liệu eSpeak và worker, tách riêng với ba giọng.
App dùng commit và SHA-256 cố định trong `reviewtrans/core/piper_runtime.py`.
Việc thay đổi bộ chạy không làm mất hiệu lực của các model đã lưu.
ZIP khoảng 76 MB, bộ chạy giải nén khoảng 164 MB. App giữ ZIP để có thể khôi phục offline.
Nếu máy không có mạng, chép ZIP nguyên tên vào `piper-runtime/` trong thư mục dữ liệu
và chuẩn bị sẵn model giọng. App kiểm tra ZIP rồi giải nén trong thư mục tạm trước khi sử dụng.

Với source checkout mới, có thể tự tạo runtime Piper bằng `python scripts/prepare_piper.py`.
Đóng gói thông thường không kèm trọng số Piper và không cần token khi build.
Gói `--bundle-asr` vẫn có thể kèm bộ nhận dạng/model đã cài để dùng offline ngay.
