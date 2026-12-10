# Piper nội bộ

ReviewTrans khởi động một tiến trình Piper CPU khi mở ứng dụng. Trong Providers → TTS,
chọn **Piper nội bộ** và chọn Ngọc Huyền New, Ban Mai hoặc Mai Phương. Worker giữ
giọng đang dùng trong RAM, đổi model khi cần và thoát khi đóng ReviewTrans.

`voices/` chứa một cặp `.onnx` và `.onnx.json` cho mỗi giọng. `runtime/` là Python
3.11 x64 độc lập với Piper, ONNX Runtime và dữ liệu eSpeak. Khi chạy bản mã nguồn
trên Windows từ checkout mới, cài thư viện ReviewTrans rồi chạy
`python scripts/prepare_piper.py` một lần để tạo runtime. Bản build tự thực hiện
bước này và kèm toàn bộ thư mục bên cạnh ReviewTrans.exe.

Kho Git chỉ chứa mã nguồn, danh sách thư viện và cấu hình giọng; các file `.onnx`
và `runtime/` không được commit. Trước khi tạo âm thanh hoặc build bản phát hành,
cần có đủ các cặp `ngochuyennew.onnx` / `ngochuyennew.onnx.json`, `banmai.onnx` /
`banmai.onnx.json` và `maiphuong.onnx` / `maiphuong.onnx.json` trong `voices/`.
Kho Hugging Face và cơ chế tải giọng sẽ được thiết lập ở bước phân phối model tiếp theo.

Piper 1.8.0 dùng GPL-3.0-or-later. Ba model được chép từ bộ giọng cục bộ.
Thư mục nguồn không có tài liệu cấp quyền phân phối các model.
