# ReviewTrans Studio — Kế hoạch sửa lỗi và tối ưu

Đợt rà soát ngày 14/12/2026 trên phiên bản `6800b37` ghi nhận **7 lỗi đã tái hiện** và **8 đề xuất nâng cấp**. Các ô bên dưới dùng để theo dõi tiến độ. Chỉ đánh dấu hoàn thành sau khi kiểm tra đạt tiêu chí của từng mục.

| Giai đoạn | Trọng tâm | Điều kiện chuyển giai đoạn |
| --- | --- | --- |
| 1 | Sửa 7 lỗi và bổ sung sao lưu | Các tình huống từng gây mất dữ liệu hoặc xuất sai đều có kiểm thử đạt. Khôi phục được bản sao lưu. |
| 2 | Kiểm tra chất lượng trước khi xuất | Tự sửa bản dịch trước khi tạo giọng, giữ nguyên câu người dùng đã khóa và cho phép kiểm tra lại cả lô video. |
| 3 | Tối ưu thao tác và tài nguyên | Có thể hoàn tác, sửa nhiều tập, theo dõi chi phí và dọn cache an toàn. |

## Giai đoạn 1 — Bảo vệ dữ liệu và sửa lỗi xử lý video

**Hoàn tất ngày 14/12/2026 · 8/8 mục.** Đã bổ sung 44 bài kiểm thử. Lần chạy cuối có 452 bài đạt, 24 kiểm thử phụ đạt và 1 bài bỏ qua vì máy thiếu 7-Zip để tạo mẫu BCJ2. Cả hai bài kiểm thử Piper đã chạy với bản sao của ba giọng offline.

**Thử nghiệm hai tập trùng tên** — Đã nhập SRT, dùng phản hồi dịch giả lập, lồng tiếng bằng Piper và xuất bằng FFmpeg. Hai tập đều có 7 giây hình và 1 giây âm thanh gốc. Kết quả có hai cặp MP4 và SRT riêng, đủ 7 giây hình. Khi sửa câu số 2, chỉ giọng câu đó được tạo lại. Khôi phục mốc cũ trả về đúng bản dịch và cảnh báo thiếu tệp giọng cũ của câu số 2.

**Phạm vi kiểm tra** — Dùng project tạm và Qt chạy ẩn. Chưa kiểm tra API dịch trả phí hoặc độ chính xác của Paraformer trên phim thực tế.

**Theo dõi thêm** — Trong kiểm thử giao diện TTS chạy ẩn, Windows đôi lúc ghi ngoại lệ `0xe24c4a02` lúc libmpv tạo vùng hiển thị. Đã tái hiện trên cả mã gốc `6800b37` và mã sau giai đoạn 1. Các lần đối chiếu đều qua kiểm thử và trả mã thoát 0. Chưa xác định ảnh hưởng khi chạy giao diện thông thường.

**Sao lưu và khôi phục** — Vào **Project → Sao lưu / Khôi phục…** để tạo bản sao hoặc chọn mốc. Nếu project không mở được, nhấp chuột phải vào tên project trong danh sách để khôi phục. Hãy đợi các tác vụ của project kết thúc hoặc hủy chúng trước khi khôi phục.

Mốc sao lưu chứa cấu hình project, ngữ cảnh, thông tin video và danh sách câu. Video gốc, ảnh, nhạc và tệp lồng tiếng không nằm trong bản sao. Sau khi khôi phục, app liệt kê những câu có liên kết tới tệp giọng đọc bị thiếu. Chạy **Lồng tiếng** để tạo lại phần còn thiếu.

### Mức cao

- [x] **1.1. Ngăn ghi đè video và phụ đề khi trùng tên**
  - **Đã tái hiện** — Xuất lần lượt `A/tap.mp4` và `B/tap.mp4` vào cùng thư mục. Video 4 giây và SRT của tập B thay thế cả hai tệp của tập A. Nếu chọn thư mục nguồn làm nơi xuất, đường dẫn đích còn có thể trùng tệp gốc.
  - **Đã thực hiện** — Khi nhiều tập trùng tên, app thêm mã video vào tên xuất. Nếu đích đã có tệp khác, app tìm tên trống cho cả video và SRT. Khi xuất lại đúng bản trước, có thể lưu bản mới, ghi đè hoặc hủy. App kiểm tra lại tệp đích trước khi công bố kết quả.
  - **Nghiệm thu** — Hai tập giữ đúng thời lượng, nội dung SRT và đường dẫn kết quả riêng. Tệp nguồn không đổi. Xuất lại cùng một tập xử lý đúng lựa chọn của người dùng.
  - **Mã liên quan** — [output.py](../reviewtrans/core/pipeline/output.py) · `destinations`, `publish` và [render.py](../reviewtrans/core/pipeline/render.py) · `run_render`.

- [x] **1.2. Giữ đủ hình khi âm thanh gốc kết thúc sớm**
  - **Đã tái hiện** — Video có 5 giây hình và 1 giây tiếng chỉ xuất được 1 giây.
  - **Đã thực hiện** — FFmpeg bù khoảng lặng cho bản trộn và đầu ra khi tiếng ngắn hơn hình. Khi giọng đọc dài hơn video, app vẫn kéo dài khung hình cuối.
  - **Nghiệm thu** — Mẫu trên xuất đủ 5 giây hình, sai số tối đa một khung hình. Kiểm tra thêm video không có tiếng, video có lời đọc dài hơn hình và bản xuất thử 15 giây.
  - **Mã liên quan** — [mix.py](../reviewtrans/core/pipeline/mix.py) · `run_mix` và [render.py](../reviewtrans/core/pipeline/render.py) · `build_render_plan`.

- [x] **1.3. Gán kết quả dịch đúng câu khi người dùng đang chỉnh sửa**
  - **Đã tái hiện** — Với ba câu A, B, C, bắt đầu dịch B rồi xóa A trước khi nhận phản hồi giả lập. Sau khi đánh lại số thứ tự, bản dịch của B được gán cho C.
  - **Đã thực hiện** — Trong phiên sửa, mỗi yêu cầu giữ tham chiếu đến câu và bản sao nội dung lúc gửi. App kiểm tra lại cả hai khi nhận kết quả dịch hoặc giọng đọc. Nếu câu bị thay đổi hoặc xóa, thanh trạng thái báo số kết quả đã bỏ qua.
  - **Nghiệm thu** — Thử chèn, xóa, tách, gộp và sửa câu lúc chờ phản hồi. Kết quả không chuyển sang câu khác hoặc ghi đè nội dung vừa sửa. Thông báo khi bỏ qua kết quả đã lỗi thời.
  - **Mã liên quan** — [editor.py](../reviewtrans/ui/pages/editor.py) · `_renumber`, `_translate_selected`, `_tts_selected`.

- [x] **1.4. Ngăn ghi đè khi không đọc được dữ liệu project**
  - **Đã tái hiện** — Khi `segments.json` bị cắt giữa chừng, app đọc thành danh sách rỗng. Chạy bước dịch khiến tệp lỗi bị thay bằng `[]`.
  - **Đã thực hiện** — App phát hiện lỗi đọc và lỗi cấu trúc JSON ở dữ liệu project, ngữ cảnh, video và danh sách câu. App kiểm tra lại tệp hiện có trước khi ghi, báo đường dẫn lỗi và hướng dẫn khôi phục.
  - **Nghiệm thu** — Mở project lỗi, thử tự lưu và chạy hàng đợi. Nội dung tệp lỗi vẫn nguyên vẹn. Project mới có danh sách câu rỗng hợp lệ vẫn hoạt động.
  - **Mã liên quan** — [store.py](../reviewtrans/core/store.py) · `_read_json`, `load_segments` và [runner.py](../reviewtrans/core/pipeline/runner.py) · `save`.

### Mức trung bình

- [x] **1.5. Cảnh báo khi lời đọc cũ không khớp bản dịch mới**
  - **Đã tái hiện** — Sửa bản dịch rồi chọn **Xuất video**. SRT chứa câu mới nhưng bản trộn vẫn phát tệp âm thanh của câu cũ.
  - **Đã thực hiện** — Khi trộn hoặc xuất từ hàng đợi, app đối chiếu nội dung, giọng, tốc độ và tệp của các câu có mã TTS. Người dùng chọn tạo lại riêng câu đã đổi, bỏ giọng cũ hoặc hủy. Bản nghe thử tự loại giọng cũ. Xuất thử cho phép bỏ giọng cũ hoặc hủy.
  - **Nghiệm thu** — Sửa một câu trong ba câu rồi xuất từ Editor và hàng đợi. App phát hiện đúng câu cũ, giữ hai câu còn lại và không dùng lại giọng cũ khi bản dịch đã bị xóa.
  - **Mã liên quan** — [tts.py](../reviewtrans/core/pipeline/tts.py) · `stale_voices`, `voices_for_mix` và [mix.py](../reviewtrans/core/pipeline/mix.py) · `run_mix`.

- [x] **1.6. Thực hiện đúng lệnh nhận dạng lại trong Editor**
  - **Đã tái hiện** — Chọn **Nhận dạng** rồi xác nhận thay thế các câu hiện có. Hàng đợi vẫn bỏ qua bước này. Lệnh **Nhận dạng lại** ở trang Project xử lý đúng.
  - **Đã thực hiện** — Editor yêu cầu xác nhận khi chạy riêng bước nhận dạng nếu đã có câu. Sau khi xác nhận, app chuyển lệnh nhận dạng lại cho hàng đợi. Chạy các bước còn thiếu vẫn giữ các câu hiện có.
  - **Nghiệm thu** — Dùng hai SRT khác nhau để kiểm tra. Xác nhận thì nhận nội dung mới. Hủy, nhận dạng lỗi hoặc kết quả rỗng thì giữ câu và bản dịch cũ.
  - **Mã liên quan** — [editor.py](../reviewtrans/ui/pages/editor.py) · `run_steps`, [projects.py](../reviewtrans/ui/pages/projects.py) · `recognize_again` và [runner.py](../reviewtrans/core/pipeline/runner.py) · `run`.

- [x] **1.7. Làm mới thông tin và cache khi thay video nguồn**
  - **Đã tái hiện** — Đổi video 2 giây sang video 4 giây có độ phân giải khác. App giữ kích thước và âm thanh tách từ nguồn cũ, bản xuất chỉ dài 2 giây.
  - **Đã thực hiện** — FFprobe kiểm tra video trước khi đổi. Người dùng chọn giữ hoặc xóa các câu. App cập nhật thông tin hình, thời lượng, dạng sóng và bản trộn. Cache nhận dạng phân biệt đường dẫn, kích thước và thời điểm sửa tệp.
  - **Nghiệm thu** — Timeline, thông tin video, âm thanh nhận dạng và bản xuất đều khớp nguồn 4 giây. Chọn tệp không đọc được vẫn giữ nguồn cũ. Kiểm tra cả tệp thay thế có thời gian sửa đổi cũ hơn cache.
  - **Mã liên quan** — [editor.py](../reviewtrans/ui/pages/editor.py) · `_change_source` và [asr.py](../reviewtrans/core/pipeline/asr.py) · `audio_cache_path`, `extract_audio`.

### Nâng cấp phòng ngừa

- [x] **1.8. Sao lưu và khôi phục project tự động**
  - **Đã thực hiện** — App tự tạo mốc trước khi nhận dạng lại, đổi nguồn, xóa video, áp cấu hình hàng loạt, dịch lại toàn bộ và các thao tác thay thế nhiều câu. Mỗi project giữ tối đa 10 mốc với tổng dung lượng 128 MiB trong `backups/`. Nếu dữ liệu hiện tại bị hỏng, phần dữ liệu đọc được lưu riêng trong tệp `damaged-*.json.gz` khi khôi phục.
  - **Nghiệm thu** — Sau khi nhận dạng lại hoặc làm hỏng tệp trên project mẫu, khôi phục được câu gốc, bản dịch, trạng thái khóa và ngữ cảnh. Nếu thiếu tệp lồng tiếng, app chỉ rõ câu cần tạo lại.

  - **Mã liên quan** — [backups.py](../reviewtrans/core/backups.py) · `backup`, `restore` và [projects.py](../reviewtrans/ui/pages/projects.py) · `_backups`.

Các kiểm thử hồi quy giai đoạn 1 nằm trong [kiểm thử xuất video](../tests/test_phase1_export.py), [kiểm thử Editor và hàng đợi](../tests/test_phase1_editor.py) và [kiểm thử lưu trữ](../tests/test_phase1_storage.py).

## Giai đoạn 2 — Kiểm tra chất lượng bản dịch và thành phẩm

Triển khai kiểm tra cục bộ trước, sau đó bổ sung các tùy chọn dùng AI. Tận dụng trạng thái câu và lồng tiếng đã có trong Editor.

**Mốc hiệu năng dùng cho cả giai đoạn 2** — Giữ nguyên đường dịch mặc định, không tự gọi thêm API rà soát, rút gọn hoặc tạo giọng thử. Chỉ quét sâu WAV khi người dùng chọn QC. Chạy `python scripts/benchmark_translation.py` trước và sau mỗi đợt trên cùng máy. Dùng `--baseline-ms` với kết quả trước sửa để cảnh báo nếu phần xử lý cục bộ tăng quá 5%. Đây là ngưỡng kỹ thuật đề xuất. Phải kiểm tra thêm số lượt gửi và kích thước nhóm câu.

**Đo ngày 16/12/2026** — Đã tối ưu đọc danh sách câu bằng cách dùng lại thông tin kiểu dữ liệu của từng lớp. Tập mẫu 600 câu vẫn gửi 3 lượt giả lập, mỗi lượt 200 câu. Thời gian xử lý cục bộ giảm từ 207,9 ms ở `4453a2f` xuống 151,0 ms (giảm 27,4%). Mỗi phiên bản đo ba đợt xen kẽ trên cùng máy, lấy trung vị của ba kết quả. Mỗi đợt bỏ một lượt làm nóng rồi đo 11 lần. Phép đo gồm đọc, dịch giả lập và lưu dữ liệu, không tính thời gian mạng, cập nhật ngữ cảnh, lồng tiếng hoặc xuất video.

- [x] **2.1. Bảng kiểm tra chất lượng trước khi xuất (QC)**
  - **Đã thực hiện ngày 16/12/2026 trên nền `4453a2f`** — Nút QC ở Project, Editor và Hàng đợi. Kiểm tra nhanh lúc xuất. Khi thử lại sau khi thay bản dịch và WAV 440 Hz bằng WAV 880 Hz, video đã dùng âm 880 Hz và SRT mới. Giữ bản trộn khi còn khớp.
  - **Đã kiểm tra** — Lô bốn tập ghi nhận đúng 8 cảnh báo trên 6 câu và 1 tập thiếu nguồn. Ba tập còn lại đều xuất đủ 10 giây kèm SRT. Sửa hai tập có cảnh báo rồi mở lại project chỉ còn lỗi thiếu nguồn. Đã bổ sung 17 kiểm thử. Toàn bộ có 468 bài đạt và 2 bài Piper bỏ qua vì thiếu bộ chạy kèm đủ ba giọng offline. Đã thử riêng giọng Ngọc Huyền New. Một lượt chạy Qt ẩn ghi ngoại lệ libmpv đã nêu ở giai đoạn 1. Lượt cuối trả mã 0.
  - Tổng hợp theo tập và theo lô các câu chưa dịch, còn ký tự ngôn ngữ nguồn, thiếu hoặc cũ giọng đọc, vượt tốc độ cho phép, chồng thời gian và nằm ngoài video. Kiểm tra đường dẫn xuất, tệp nguồn và dung lượng trống.
  - Phân biệt lỗi cần dừng với cảnh báo có thể bỏ qua. Cho phép nhấn vào từng dòng để mở đúng tập, đúng câu và kiểm tra lại sau khi sửa.
  - **Nghiệm thu** — Chạy thử một lô có cả tập hợp lệ và tập chứa lỗi đã biết. Bảng đếm đúng từng loại, không báo thiếu TTS khi đã tắt lồng tiếng và không dừng cả lô vì một cảnh báo.

- [ ] **2.2. Rà soát và tự động sửa bản dịch bằng AI theo ngữ cảnh phim**
  - **Phương án đã chốt ngày 16/12/2026.** Khi bật rà soát, tự động áp dụng mọi bản sửa hợp lệ của AI trước khi tạo giọng. **Chỉ câu người dùng đã khóa được miễn sửa.** Câu đã chỉnh tay nhưng chưa khóa vẫn được tự sửa. Không phân loại lỗi để chờ duyệt, không đặt ngưỡng tin cậy và không dừng hàng đợi để hỏi xác nhận.
  - Với tập 20–50 câu dịch trong một nhóm và cần cập nhật ngữ cảnh, giữ 2 lượt API khi thành công ngay. Chỉ lượt dịch nhận prompt chỉ dẫn chung của project (`project.instructions`). Lượt cập nhật ngữ cảnh kiêm rà soát dùng dữ liệu phim và quy tắc rà soát riêng. Không gửi lại prompt chung, không gọi API riêng để rà soát.
  - Lưu lịch sử theo tập và câu, gồm bản trước, bản sau và lý do. Cho phép xem báo cáo sau khi chạy và hoàn tác theo câu, tập hoặc cả project.
  - **Nghiệm thu** — Chạy thử lô 200 tập giả lập không cần xác nhận. Kiểm tra cả câu khóa trong lúc chờ API, bản sửa dùng cho TTS và SRT, lịch sử và hoàn tác. Lỗi riêng ở phần rà soát không làm mất cập nhật ngữ cảnh hợp lệ hoặc phát sinh lượt gọi lại. Đo trên cùng 10–20 tập thực tế, mục tiêu thời gian trung bình cả hai lượt tăng tối đa 5%. Xem [thiết kế và cách đo](nghien-cuu-giai-doan-2.md).

- [x] **2.3. Rút gọn câu dịch vượt thời lượng**
  - **Đã triển khai ngày 17/12/2026.** Editor, Timeline và QC phân biệt câu tự vượt khung với câu bị trễ theo. Có thể tới câu gây trễ, so sánh giọng, dùng lại WAV đã thử và hoàn tác từng câu sau khi mở lại project.
  - **Chạy lô.** Tùy chọn tự rút gọn trong Cấu hình project mặc định tắt. Xin bản ngắn trong lượt cập nhật ngữ cảnh sẵn có. Mỗi câu chưa khóa tự vượt khung chỉ thử một bản. Nếu thiếu bản ngắn, giọng không đạt hoặc vẫn dài thì giữ nguyên và chạy tiếp. TTS trực tuyến có thể tính phí cho bản thử.
  - **Đã kiểm tra.** 33 kiểm thử mới. Toàn bộ có 503 bài đạt, 2 bài Piper cần đủ ba giọng bị bỏ qua. Tập thử 90 giây, 40 câu với giọng Ngọc Huyền New tạo thêm 3 WAV và giảm từ 8 xuống 2 câu trễ. Đã kiểm tra MP4, SRT và dùng lại WAV. Lượt API ngôn ngữ được giả lập.
  - **Hiệu năng cần theo dõi.** Mục tiêu cộng dồn của giai đoạn 2 là tăng tối đa 5% thời gian hoàn thành trung bình một tập. Đo riêng chi phí gọi AI thực tế và chất lượng bản rút gọn trước khi cân nhắc bật mặc định.

## Giai đoạn 3 — Tối ưu thao tác, chi phí và lưu trữ

- [ ] **3.1. Hoàn tác và làm lại trong Editor**
  - Hỗ trợ `Ctrl+Z` và `Ctrl+Y` cho sửa nội dung, thời gian, tách, gộp, xóa và chỉnh sửa hàng loạt.
  - **Nghiệm thu** — Hoàn tác và làm lại một chuỗi thao tác khôi phục đúng thứ tự, nội dung, mốc thời gian và trạng thái khóa. Lịch sử không áp dụng nhầm sang video khác.

- [ ] **3.2. Tìm và thay thế trên nhiều tập**
  - Cho chọn phạm vi, xem trước số câu ảnh hưởng và loại trừ câu khóa. Đánh dấu giọng đọc cần cập nhật sau khi thay bản dịch.
  - **Nghiệm thu** — Thay tên nhân vật trên hai tập được chọn, giữ nguyên tập ngoài phạm vi và câu khóa. Có thể hoàn tác cả lần thay thế.

- [ ] **3.3. Thống kê sử dụng và chi phí API**
  - Tổng hợp token, ký tự lồng tiếng và số lần gọi theo nhà cung cấp, video và project. Tách số liệu API trả về khỏi chi phí ước tính theo đơn giá cấu hình.
  - **Nghiệm thu** — Đối chiếu với phản hồi API mẫu, bao gồm lượt thử lại và câu dùng cache. Nếu thiếu đơn giá, hiển thị chưa xác định. Không ghi khóa API vào báo cáo.

- [ ] **3.4. Dọn cache theo dung lượng**
  - Hiển thị dung lượng theo project và loại tệp. Cho xem trước dung lượng có thể giải phóng, đặt ngưỡng dọn tự động và ưu tiên tệp tạm có thể tạo lại.
  - **Nghiệm thu** — Dọn khi có tác vụ đang chạy vẫn giữ tệp đang sử dụng, giọng đọc được tham chiếu, bản sao lưu, video nguồn và thành phẩm. Mở lại project và xuất thử thành công.

## Kiểm tra sau mỗi giai đoạn

Mốc đối chiếu ban đầu gồm **406 bài kiểm thử đạt, 3 bài bỏ qua và 24 kiểm thử phụ đạt**. Một bài cần 7-Zip và hai bài cần bộ chạy Piper cùng đủ ba giọng offline. Đợt rà soát dùng video mẫu, FFmpeg thực tế và phản hồi dịch giả lập. Chưa đánh giá chất lượng dịch qua API thật hoặc độ chính xác nhận dạng trên phim thực tế.

1. Bổ sung kiểm thử cho từng lỗi đã sửa và chạy lại toàn bộ bộ kiểm thử. Ghi rõ nguyên nhân nếu có bài bị bỏ qua.
2. Thử một project nhiều tập từ nhập SRT đến xuất video. Đối chiếu nội dung SRT, lời đọc, thời lượng và đường dẫn của từng tập.
3. Dừng và tiếp tục hàng đợi, đóng rồi mở lại project để kiểm tra dữ liệu đã lưu. Ghi kết quả kiểm tra và phiên bản hoàn thành bên cạnh từng mục.
