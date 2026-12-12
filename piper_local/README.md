# Piper nội bộ

ReviewTrans khởi động một tiến trình Piper CPU khi mở ứng dụng. Trong Providers → TTS,
chọn **Piper nội bộ** và chọn Ngọc Huyền New, Ban Mai hoặc Mai Phương. Worker giữ
giọng đang dùng trong RAM, đổi model khi cần và thoát khi đóng ReviewTrans.

Mỗi giọng cần một cặp `.onnx` và `.onnx.json`. `runtime/` là Python
3.11 x64 độc lập với Piper, ONNX Runtime và dữ liệu eSpeak. Trên Windows x64, nếu thiếu
bộ chạy đi kèm, app tự khôi phục vào `piper-runtime/` trong thư mục dữ liệu khi cần.
Cũng có thể chọn **Tài nguyên → Cài bộ chạy Piper**. Lần tải đầu cần quyền đọc kho
Hugging Face nếu chưa có ZIP dự phòng. Bản build chạy `python scripts/prepare_piper.py`
và kèm bộ chạy cạnh ReviewTrans.exe.

Kho Git chứa mã nguồn, danh sách thư viện và catalog model đã khóa phiên bản.
App tự tải giọng đang dùng từ kho Hugging Face vào `data/models/piper/`
(bản cài đặt dùng thư mục dữ liệu người dùng), kiểm tra SHA-256 và giữ lại để chạy offline.
Không cần chép model thủ công. Các file cục bộ sẵn có trong `voices/` vẫn được dùng
nếu khớp catalog, kể cả khi mất mạng. Bản build chỉ kèm bộ chạy; model giọng không gộp vào bộ cài.

Kho hiện private. Kết nối trong **Tài nguyên → Kho model** bằng token có quyền đọc kho
hoặc đăng nhập `hf auth login` trên máy đó. Xem [hướng dẫn tải model](../docs/model-downloads.md).

Piper 1.8.0 dùng GPL-3.0-or-later. Ba model được chép từ bộ giọng cục bộ.
Thư mục nguồn không có tài liệu cấp quyền phân phối các model.
