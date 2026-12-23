# Giai đoạn 2 — Kiểm tra chất lượng bản dịch và thành phẩm

**Nghiên cứu ngày 16/12/2026 trên `main` tại `4453a2f`.** Đối chiếu [kế hoạch gốc](ke-hoach-sua-loi-va-toi-uu.md) với 14 commit và thử trên project tạm. Các mô tả lỗi và số dòng mã bên dưới áp dụng cho mốc này.

**Cập nhật ngày 17/12/2026.** Đã sửa lỗi thử lại bước xuất, bổ sung [bảng QC cục bộ](huong-dan-su-dung.md#kiểm-tra-trước-khi-xuất) và [rút gọn câu thoại](huong-dan-su-dung.md#rút-gọn-câu-thoại). Mục 2.2 vẫn ở bước thiết kế.

**Quyết định cho 2.2.** Khi bật rà soát AI, tự sửa bản dịch trước khi tạo giọng và lưu lịch sử để xem lại sau khi chạy cả lô. Chỉ câu người dùng đã khóa được miễn sửa. Bước nghe thử và duyệt câu rút gọn ở mục 2.3 vẫn giữ nguyên.

## Lỗi đã tái hiện — Thử lại bước xuất có thể dùng bản trộn cũ

Đã tái hiện qua `AppState.enqueue` và `JobQueue.retry_failed`, với Qt chạy ẩn, FFmpeg thật và hai âm đơn tần để phân biệt nội dung. Có thể lặp lại trên project thử như sau.

1. Tạo video không tiếng dài 2 giây và một câu từ 0 đến 1,5 giây. Đặt bản dịch `old`, gắn WAV 440 Hz, thời lượng 1,5 giây và `tts_key` hợp lệ. Đặt thư mục xuất trỏ tới một tệp thường đã có.
2. Yêu cầu xuất. Bước trộn thành công, bước xuất lỗi khi tạo thư mục đích trên Windows. Kiểm tra `completed_steps` có `mix`.
3. Sửa thư mục đích. Đổi bản dịch thành `new`, thay bằng WAV 880 Hz với khóa đúng, đánh dấu `mark_stale_from("mix")` và lưu. Cả hai WAV đều qua kiểm tra của `tts_path`.
4. Thử lại tác vụ lỗi. Sau đó tạo tác vụ xuất mới trên cùng dữ liệu. Giải mã một giây âm thanh từ giây 0,25 và đếm số lần tín hiệu đi từ không dương sang dương.

| Lượt xuất | SRT | Số lần qua 0 theo chiều dương trong 1 giây | Kết luận |
| --- | --- | ---: | --- |
| Thử lại từ bước xuất | `new` | 439 | Còn âm cũ. Trạng thái lưu là `mix=stale`, `render=done`. |
| Tác vụ xuất mới | `new` | 879 | Đúng âm mới. |

**Nguyên nhân** — [JobQueue.retry_failed](../reviewtrans/ui/jobs.py#L339) giữ tiến độ và bắt đầu từ bước lỗi. [VideoPipeline.run](../reviewtrans/core/pipeline/runner.py#L62) cắt các bước trước `render`. Trong [nhánh xuất](../reviewtrans/core/pipeline/runner.py#L159), khi giọng mới đã khớp, `voices_for_mix` trả về chính danh sách đầu vào. Điều kiện trộn lại không kích hoạt và `cache/mix.wav` cũ vẫn được dùng. Việc xác minh từng tệp giọng chưa chứng minh các tệp đó đã nằm trong bản trộn.

**Cách xử lý đề xuất** — Trước khi tái sử dụng `mix.wav`, kiểm tra trạng thái, tệp và dấu vết đầu vào của lần trộn thành công. So sánh nguồn, âm gốc và nhạc nền đang dùng, cấu hình âm thanh, thứ tự, thời điểm thực phát, tốc độ và các tệp giọng thực sự tham gia sau lựa chọn bỏ qua hoặc tạo lại. Gắn dấu vết với đúng phiên bản tệp trộn. Khi WAV thay nội dung nhưng giữ tên, cần kiểm tra cả [cache của track lồng tiếng](../reviewtrans/core/pipeline/mix.py#L95). Nếu thay đổi hoặc thiếu bằng chứng, chạy lại từ `mix`, đồng thời xử lý cả `start_at` và `completed_steps`. Khi đầu vào và bản trộn còn nguyên, giữ hành vi bỏ qua bước trộn theo [kiểm thử khôi phục hàng đợi](../tests/test_queue_recovery.py#L32). Kiểm tra cả tạm dừng rồi tiếp tục.

**Cách làm tạm trên bản hiện tại** — Nếu đã sửa giọng hoặc thời gian sau một lần xuất lỗi, chọn [**Editor → Xuất video**](../reviewtrans/ui/pages/editor.py#L458) để tạo tác vụ mới có bước trộn. [Chạy lại từ trang Hàng đợi](../reviewtrans/ui/pages/queue.py#L384) có thể tự tiếp tục tác vụ đang lỗi.

## Những phần có thể dùng lại

| Commit | Liên quan đến giai đoạn 2 |
| --- | --- |
| `ad73dec` | Đã có ngữ cảnh theo tập, dịch theo nhóm câu, bảng câu, lập lịch phát giọng và tiếp tục tác vụ. |
| `eb12469`, `9f31bdb` | Cấu hình hàng loạt, xem trước hàng đợi và ước lượng dung lượng theo chế độ xuất. QC cần dùng đúng cấu hình của từng tác vụ. |
| `6c542bf`, `7289119` | Có bộ chạy Piper và công cụ đọc văn bản riêng. Nghe thử câu dịch nên đi qua đường lồng tiếng video để giữ đúng giọng và tốc độ. |
| `6800b37`, `4453a2f` | Mốc trước giai đoạn 1 và commit hoàn tất. Giữ cơ chế bảo vệ cặp video/SRT, sao lưu, bỏ kết quả đến muộn và hỏi cách xử lý giọng cũ. |

## 2.1 — Bảng QC cục bộ

### Một báo cáo dùng chung cho các đường xuất

- **Kiểm tra độc lập** cho tập hiện tại, các tập đã chọn hoặc cả project. Lưu phần đang sửa bằng `AppState.flush()` trước khi lấy bản sao. Nếu lưu lỗi, thông báo ngay. Quét trên luồng nền, có tiến độ và hủy. Không gọi API, không tổng hợp giọng, không thay đổi project trong lúc quét.
- **Khi chuẩn bị chạy**, cho biết tập nào còn chờ nhận dạng, câu nào còn chờ dịch hoặc tạo giọng theo các bước đã chọn. Tách số câu đang chờ xử lý khỏi số câu còn lỗi. Câu khóa chưa dịch không được tự tính là sắp dịch. Áp dụng cấu hình lô lên bản sao như [luồng chạy thật](../reviewtrans/ui/jobs.py#L156).
- **Ngay trước trộn và xuất**, dùng lại quy tắc trên dữ liệu thực của tác vụ, kể cả khi thử lại. Kiểm tra đầu vào trước trộn, tính lịch sau quyết định về giọng cũ, xác minh bản trộn và đích trước xuất. Dùng lại hộp thoại xử lý giọng cũ của giai đoạn 1, tránh hỏi lặp. Cảnh báo thông thường được ghi vào báo cáo, không mở hộp thoại cho từng câu.
- **Điểm nối giao diện** — [Project](../reviewtrans/ui/pages/projects.py#L633) gọi `confirm_run`. [Editor](../reviewtrans/ui/pages/editor.py#L1685) và [Hàng đợi](../reviewtrans/ui/pages/queue.py#L360) có đường chạy khác. Xuất thử 15 giây gọi trực tiếp `run_mix` và `run_render`. Đặt quy tắc trong mô-đun lõi dùng chung, ví dụ `core/pipeline/qc.py`. Giữ phần tổng hợp và điều hướng ở UI.
- **Tìm và sửa** — Mỗi dòng có mức độ, loại, tập, số câu, thời điểm, bằng chứng và hành động. Đếm một lần cho mỗi loại trên mỗi câu, hiển thị riêng tổng số câu khác nhau. Lỗi tệp thuộc tập. Khi mở dòng, kiểm tra project, video và nội dung câu, gỡ bộ lọc đang che câu rồi chọn và tua đến đúng mốc. [Số câu có thể đổi](../reviewtrans/ui/pages/editor.py#L1245). Nếu dữ liệu đã thay đổi và không xác định chắc chắn câu, yêu cầu quét lại. Giữ phạm vi lô khi trở về bảng.

### Quy tắc đề xuất

| Kiểm tra | Xử lý |
| --- | --- |
| Dữ liệu hoặc nguồn không đọc được | Chặn tập liên quan. Kiểm tra tệp và luồng hình dù đã có thông số trong project. Chỉ bắt buộc SRT đầu vào nếu tác vụ thực sự nhập lại SRT. |
| Đích xuất và dung lượng | Chặn khi đích chắc chắn bất khả dụng hoặc hết chỗ. Cảnh báo khi ước lượng vượt dung lượng trống hoặc thiếu dữ kiện. Giữ quyền quyết định tên cuối ở [destinations và publish](../reviewtrans/core/pipeline/output.py). |
| Thiếu bản dịch | Cảnh báo khi có câu gốc và `text.strip()` rỗng. Thử xuất video 3 giây với cả phụ đề trên hình và lồng tiếng tắt vẫn thu được SRT chứa `快走` từ [display_text và run_render](../reviewtrans/core/pipeline/render.py#L345). |
| Còn chữ nguồn | Cảnh báo theo cặp ngôn ngữ, ưu tiên Trung → Việt. Với nguồn tự nhận diện, đối chiếu hệ chữ của câu gốc. Loại tên và thuật ngữ được chốt giữ nguyên. Không suy ra sai ngôn ngữ chỉ từ chữ Latin hoặc chữ Hán dùng chung giữa hai ngôn ngữ. |
| Mốc thời gian | Chặn mốc không hữu hạn hoặc kết thúc không sau bắt đầu. Cảnh báo mốc âm, mốc vượt thời lượng hình và phụ đề giao nhau. Xét cả khoảng lồng nhau, đánh dấu từng câu liên quan một lần. Hai câu chạm biên không tính là chồng. |
| Giọng đọc | Khi `tracks.dub=False`, bỏ toàn bộ cảnh báo giọng và tốc độ. Khi bật, tách thiếu tệp, tệp lỗi, giọng cũ và giọng chưa xác minh. Không tính thiếu giọng cho câu chưa dịch. Khi xóa bản dịch, loại âm cũ khỏi bản trộn. |
| Lịch phát | Tách chồng âm, trễ do câu trước, vượt trần tăng tốc và kéo dài khung hình cuối. Cảnh báo kèm số giây và tốc độ tính theo mục 2.3. |

**Phạm vi chặn** — Cho phép chạy tiếp các tập hợp lệ sau khi liệt kê rõ các tập bị chặn. Hiện [summarize_run](../reviewtrans/ui/widgets/run_preview.py#L19) có thể dừng toàn bộ lượt xem trước khi một `segments.json` hỏng. Đã thử và thấy [backup](../reviewtrans/core/backups.py#L34) cũng cần đọc đủ cả project. Nếu thao tác yêu cầu sao lưu mà mốc không tạo được, giữ nguyên cơ chế chặn ghi của giai đoạn 1 và chỉ rõ tệp cần khôi phục.

### Chi phí kiểm tra và các trường hợp dễ báo sai

- [Các hàm kiểm tra giọng](../reviewtrans/core/pipeline/tts.py#L61) phục vụ các mục đích khác nhau. Khi thử bằng WAV hỏng nhưng khóa đúng, `tts_path` trả về `None`, `stale_voices` không báo và `plan_clips` vẫn lập lịch. Với WAV cũ không có khóa, bộ trộn vẫn có thể sử dụng tệp. Nên dùng chung kết quả phân loại, cho người dùng tạo lại hoặc bỏ tệp hỏng trước trộn. Với giọng thiếu khóa, ghi rõ chưa xác minh và giữ tương thích project cũ.
- Trên máy thử, 200 WAV PCM 16-bit mono, 44,1 kHz, mỗi tệp 2 giây, mất 0,012 giây để chạy `stale_voices`, 3,693 giây để kiểm tra toàn bộ qua `tts_path` lần đầu và 0,206 giây khi lặp lại. Đây là một lần đo cục bộ. Hiện [audio_quality_error](../reviewtrans/core/audio_quality.py#L79) vẫn đọc toàn bộ tệp để lấy mã băm. Hiển thị kết quả kiểm tra nhanh trước, kiểm tra WAV ở nền và cho biết số còn chờ. Chỉ báo hoàn tất sau khi kiểm tra đủ.
- Khi tắt lồng tiếng nhưng chọn bước TTS, thử nghiệm cho thấy [xem trước](../reviewtrans/ui/widgets/run_preview.py#L58) vẫn đếm tập cần giọng và pipeline vẫn gọi bước TTS. Nên phân biệt **bật giọng trong bản xuất** với **chủ động yêu cầu tạo giọng**. QC không tự tạo giọng. Hiển thị rõ nếu tác vụ đã chọn vẫn sẽ tạo giọng.
- [ProjectStore](../reviewtrans/core/store.py#L153) tạo thư mục khi gọi `output_dir`, `cache_dir` hoặc `tts_dir`. Tách hàm tính đường dẫn thuần để quét. Tính chỗ trống theo từng ổ cho thư mục tạm của bản xuất, bản trộn và cache. Cộng các tệp được giữ lại theo lô, tính dung lượng tạm lớn nhất tại một thời điểm khi chạy tuần tự. Dùng [rate_for](../reviewtrans/core/encoding.py#L60) khi có ước lượng. Với CRF/CQ, ghi rõ dung lượng đầu ra chưa xác định.

## 2.2 — Rà soát và tự động sửa bản dịch bằng AI theo ngữ cảnh phim

**Thiết kế đã thống nhất ngày 16/12/2026, chưa triển khai phần rà soát.** Với project 150–200 tập, mỗi tập 20–50 câu trong một nhóm dịch và một lượt cập nhật ngữ cảnh, dự kiến 300–400 lượt API khi thành công ngay. Bật rà soát không tạo thêm lượt gọi.

**Chỉ câu người dùng đã khóa (`Segment.locked`) được miễn sửa.** Tự áp dụng mọi bản sửa hợp lệ cho câu chưa khóa, kể cả câu đã chỉnh tay, câu có số liệu và câu cần sửa nghĩa, diễn đạt hoặc xưng hô. Không đặt ngưỡng tin cậy, không chia nhóm chờ duyệt và không yêu cầu xác nhận trong lúc chạy. Muốn giữ nguyên một bản dịch, người dùng khóa câu đó. Khóa tên hoặc thuật ngữ chỉ quy định cách dịch của mục đó, không khóa cả câu.

### Xử lý từng tập

1. **Dịch phụ đề.** Giữ [cách ghép prompt hiện tại](../reviewtrans/core/pipeline/translate.py#L82). Chỉ lượt này nhận chỉ dẫn chung của project (`project.instructions`).
2. **Cập nhật ngữ cảnh kiêm rà soát.** Dùng [yêu cầu cập nhật hiện có](../reviewtrans/core/context.py#L153) và nhà cung cấp do [context_llm](../reviewtrans/core/pipeline/translate.py#L116) chọn. Không chèn chỉ dẫn chung vào phần hệ thống, nội dung gửi đi hoặc yêu cầu sửa phản hồi. Giữ ghi chú phong cách phim (`style_notes`), tóm tắt, nhân vật, quan hệ, tên và thuật ngữ đã chốt. Đối chiếu câu gốc, người nói và bản dịch theo trình tự để tìm lỗi nghĩa, giới tính, xưng hô và tính nhất quán. Không đánh giá quy tắc chỉ có trong prompt chung.
   - Khi bật rà soát, yêu cầu trả thêm mảng `review` chỉ chứa các câu cần sửa, mỗi mục gồm mã câu, bản sửa và lý do ngắn. Mảng rỗng nghĩa là không phát hiện lỗi. Câu khóa chỉ dùng làm ngữ cảnh.
   - Xử lý riêng phần rà soát. Nếu thiếu hoặc sai cấu trúc, ghi cảnh báo, giữ cập nhật ngữ cảnh hợp lệ và tiếp tục hàng đợi. Không gọi lại chỉ vì lỗi rà soát. Giữ cơ chế thử lại hiện có khi chính phần ngữ cảnh lỗi. Khi dùng lại ngữ cảnh đã lưu hoặc bỏ qua cập nhật, không ép gọi API để rà soát.
3. **Tự sửa trước TTS.** Kiểm tra đúng tập, đúng phiên bản câu và đọc lại trạng thái khóa ngay trước khi ghi. Nếu người dùng vừa khóa câu, giữ nguyên kể cả khi AI đã trả bản sửa. Chỉ kiểm tra tính hợp lệ về dữ liệu. Mã không tồn tại, mã trùng, nội dung rỗng hoặc phản hồi cho phiên bản câu đã thay đổi đều được ghi nhận là lỗi dữ liệu. Tiếp tục áp dụng các mục hợp lệ khác. Không ghi lại câu có nội dung không đổi.
4. **Lưu và tiếp tục.** Ghi bản dịch đã sửa và lịch sử trước khi chuyển sang TTS. Tính lại dấu vết ngữ cảnh (`context_fingerprint`) theo nội dung cuối cùng đã lưu để tránh gọi lại API do chính lần tự sửa. Dùng cùng bản dịch cho TTS và SRT, chỉ tạo lại giọng đã cũ hoặc còn thiếu. Khi chạy tiếp sau gián đoạn, không áp dụng hay ghi lịch sử hai lần cho cùng một thay đổi.

### Báo cáo và hoàn tác

Lưu lịch sử trên đĩa theo lượt chạy, tập và mã câu, kèm câu gốc, bản dịch trước và sau khi sửa, lý do. Báo cáo tổng hợp số câu đã tự sửa, câu đã khóa và lỗi dữ liệu. Người dùng có thể xem sau khi chạy xong hoặc mở lại project.

Cho phép hoàn tác theo câu, tập hoặc cả project. Khi hoàn tác hàng loạt, kiểm tra khóa hiện tại và đối chiếu với bản sau khi sửa để tránh ghi đè thay đổi mới của người dùng. Đánh dấu giọng của câu đã khôi phục cùng bản trộn và video liên quan cần cập nhật. Không tự gọi API rà soát khi hoàn tác.

### Nghiệm thu

Chạy giả lập 200 tập, mỗi tập một nhóm dịch và một lần cập nhật ngữ cảnh thành công. Kỳ vọng 400 lượt gọi, không có hộp thoại xác nhận. Kiểm tra câu chỉnh tay chưa khóa, câu có số liệu, câu bị khóa trong lúc chờ và câu không có bản sửa. Đối chiếu nội dung đã lưu với đầu vào TTS và SRT. Mở lại project để kiểm tra báo cáo và hoàn tác ở cả ba phạm vi.

**Kiểm tra hiệu năng.** Đặt chuỗi nhận diện riêng trong chỉ dẫn chung để kiểm tra nội dung của cả hai lượt giả lập. Đo trước và sau trên cùng 10–20 tập, cùng model, cấu hình và ngữ cảnh ban đầu. Tính thời gian trung bình từ lúc bắt đầu dịch đến khi lưu xong ngữ cảnh, gồm cả thời gian chờ và thử lại. Mục tiêu tăng tối đa 5%. Lấy số token từ phản hồi Gemini khi có, không gọi thêm API để đếm. Theo dõi mốc đề xuất 30.000 token đầu vào trung bình mỗi tập và cảnh báo ở 80% hạn mức token/phút đã cấu hình theo model. Không dùng số ước tính thay cho số đo.

**Bộ mẫu đề xuất** — Chốt `小白 → Tiểu Bạch`, `明月宗 → Minh Nguyệt Tông` và quy ước đệ tử xưng “con” với sư phụ. Chuẩn bị từng câu sai tên, sai thuật ngữ, sai xưng hô, một câu đúng, một câu khóa có lỗi và một câu không rõ người nghe. Kiểm tra riêng tính đúng của thao tác bằng phản hồi giả lập. Đánh giá chất lượng gợi ý bằng người đọc song ngữ, ghi nhận cả lỗi bỏ sót và đề xuất thừa trên câu đúng.

## 2.3 — Rút gọn theo thời lượng giọng thật

**Đã triển khai ngày 17/12/2026, độc lập với 2.2.** Khi chạy cả lô, ứng dụng không dừng để hỏi từng câu. Tùy chọn tự động rút gọn mặc định tắt. [Editor](../reviewtrans/ui/widgets/shorten.py) cho phép sửa tay, nghe thử và hoàn tác từng câu.

### Kiểm tra sau triển khai

**Đo bật và tắt 2.3 ngày 17/12/2026.** Chạy `python -X utf8 -B scripts/benchmark_shortening.py --episodes 10` với [kịch bản cục bộ](../scripts/benchmark_shortening.py). Gồm 10 cặp lượt chạy xen kẽ thứ tự bật và tắt, dùng lại hai kịch bản 20 câu trên video màu trơn 320×240 dài 90 giây. Bắt đầu từ phụ đề có sẵn, giả lập phản hồi dịch và ngữ cảnh, dùng Piper Ngọc Huyền New đã nạp sẵn, trộn và xuất FFmpeg thật. Đặt trần 1,25×. Đối chiếu từng SRT với danh sách câu và kiểm tra thời lượng MP4.

| Chế độ | Trung bình một tập | Lượt gọi ngôn ngữ giả lập mỗi tập | Tổng WAV | Tổng câu trễ trên 50 ms |
| --- | ---: | ---: | ---: | ---: |
| Tắt | 6,398 giây | 2 | 200 | 25 |
| Bật | 6,511 giây | 2 | 215 | 0 |

Trung bình tăng 0,113 giây, tương đương 1,8%. Ba trong mười cặp tăng trên 5%. Đây là phép đo riêng tùy chọn 2.3 trên dữ liệu dựng, không gồm nhận dạng, độ trễ dịch vụ mạng hoặc đánh giá nghĩa của bản do AI viết. Chưa xác nhận mục tiêu 5% cộng dồn cả giai đoạn 2 trên phim thật.

- [33 kiểm thử 2.3](../tests/test_phase23.py) bao gồm khung phát, độ trễ dây chuyền, ngữ cảnh, lưu lựa chọn, chuyển tới câu gây trễ, nghe thử, hủy, áp dụng, hoàn tác, lỗi TTS và dữ liệu cũ. Lượt kiểm tra toàn bộ đạt 503 bài, bỏ qua 2 bài cần đủ ba giọng Piper.
- Với 20, 40 và 50 câu liên tục trong một nhóm, mỗi tập dùng một lượt dịch và một lượt cập nhật ngữ cảnh giả lập ở cả hai chế độ. Không có lượt thứ ba để rút gọn. Chạy tiếp với ngữ cảnh và WAV còn khớp không phát sinh lượt gọi.
- Chạy lại mẫu 40 câu bên dưới qua toàn bộ quy trình từ dịch giả lập đến tạo giọng Piper và xuất FFmpeg. Khi bật, tạo 43 WAV thay cho 40, còn 2 câu trễ. Tập có câu khóa số 31 ở giữa nên bộ dịch vốn chia thành hai nhóm liên tục. Cả hai chế độ đều có hai lượt dịch và một lượt ngữ cảnh. Đã kiểm tra SRT, thời lượng 90 giây, giọng cũ để hoàn tác và chạy tiếp.
- [Đo phần xử lý cục bộ](../scripts/benchmark_translation.py) trên 600 câu từ 188,8 ms trước khi sửa xuống 150,1 ms sau khi tối ưu ghi dữ liệu câu, cùng ba lượt dịch giả lập. Kết quả phụ thuộc tải máy. Đây chỉ là phần đọc, dịch giả lập và lưu, chưa tính TTS, mạng hay xuất video.

### Kết quả thử với 40 câu trong 90 giây

Đã dựng video thử 90 giây, gồm bốn nhóm, mỗi nhóm 10 câu. Chủ động đặt một câu dài đầu mỗi nhóm vào khe 1,25 giây tính cả khoảng nghỉ. Câu 31 bị khóa. Dùng Piper ngoại tuyến, giọng Ngọc Huyền New, tốc độ tạo giọng 1×, bật `use_gap`. Các câu rút gọn được soạn sẵn. Đây là thử nghiệm kỹ thuật trên dữ liệu dựng, chưa đo chất lượng viết lại của AI hay tỷ lệ lỗi trên phim thực tế.

| Chế độ `fit` | Số câu kết thúc muộn hơn khe trên 50 ms | Số câu bắt đầu trễ trên 50 ms | Câu tự vượt khe nếu bắt đầu đúng giờ |
| --- | ---: | ---: | --- |
| Trần 1,25×, trước sửa | 8 | 8 | 1, 11, 21, 31 |
| Trần 1,25×, sau sửa | 2 | 2 | 31 |
| Trần 1,80×, trước sửa | 4 | 4 | 1, 11, 21, 31 |
| Trần 1,80×, sau sửa | 1 | 1 | 31 |

Hai cột đếm có thể trùng câu. Ở 1,25×, chỉ cần tạo lại giọng câu 1, 11 và 21. Câu 31 giữ nguyên nên câu 32 và 33 vẫn bắt đầu trễ. Không rút hai câu này để bù cho câu khóa. Video xuất bằng FFmpeg dài 90 giây, SRT chứa ba câu mới và giữ câu khóa. Khi kiểm tra lại TTS và xuất video, ứng dụng dùng lại WAV hợp lệ và không tổng hợp thêm câu nào.

| Phép đo cục bộ | Kết quả |
| --- | ---: |
| Lập lịch và phân loại 40 câu từ thời lượng đã lưu, trung vị 500 lần | 0,060 ms |
| Tạo giọng lần đầu cho 40 câu, một lượt | 9,936 giây |
| Tạo thêm 3 WAV khi Piper đã chạy, trung vị 3 lần | 0,570 giây |

Phần tạo lại giọng tương đương khoảng 5,7% thời gian tạo giọng ban đầu. Phép đo lập lịch không gồm đọc WAV, kiểm tra sâu, giao diện hay lưu dữ liệu. Chưa đo thời gian gọi AI. Không thể dùng các số này để cam kết cả quy trình chỉ tăng 5%.

### Cách hoạt động

1. **Đồng bộ cách phát hiện.** Dùng chung kết quả từ [plan_clips](../reviewtrans/core/pipeline/mix.py#L72) cho [QC](../reviewtrans/core/pipeline/qc.py#L130), bảng câu, Editor và timeline. Phân biệt câu gây trễ, câu bị trễ do câu trước và câu đã vừa nhờ tận dụng khoảng nghỉ hoặc tăng tốc. Bộ lọc “Câu cần rút gọn” loại câu khóa. Bấm “Tới câu gây trễ” để mở câu đầu chuỗi.
2. **Rút gọn từng câu.** Hiển thị thời gian có thể dùng, độ dài WAV cần đạt, mức trễ trước và sau. Hỗ trợ nhập tay, nghe thử hai bản, áp dụng hoặc hoàn tác. Tái sử dụng WAV đã nghe. Tính lại lịch cả tập sau mỗi lần sửa.
3. **Tùy chọn cho lô lớn.** Yêu cầu một bản ngắn cho mỗi câu có nguy cơ cao trong lần cập nhật ngữ cảnh sẵn có. Không gửi lại chỉ dẫn chung của project. Sau TTS, chỉ thử các bản ngắn có câu gốc thực sự vượt khe trên 50 ms và chưa khóa. Không chặn hàng đợi khi thiếu bản ngắn hoặc thử thất bại.

### Chi phí của các cách tạo bản ngắn

| Cách tạo | Lượt API ngôn ngữ phát sinh | Chi phí và giới hạn |
| --- | --- | --- |
| Người dùng sửa trực tiếp trong Editor | 0 | Chỉ tạo WAV cho câu cần nghe hoặc áp dụng. Có thể xử lý sau khi chạy lô. |
| Xin trước bản ngắn trong lượt cập nhật ngữ cảnh | 0 khi lượt này vốn đã chạy | Tăng token và có thể tăng thời gian phản hồi. Chưa biết thời lượng WAV thật nên có thể xin thừa hoặc bỏ sót. Khi bỏ qua cập nhật ngữ cảnh, không gọi bù. |

Lượt tạo giọng được tính riêng. Với TTS trực tuyến, mỗi bản thử có thể phát sinh yêu cầu tính phí. [Giọng thử](../reviewtrans/core/pipeline/shorten.py#L170) chỉ được tổng hợp một lần. Các câu gốc vẫn dùng cơ chế thử lại của [run_tts](../reviewtrans/core/pipeline/tts.py#L138).

Để [dự báo](../reviewtrans/core/pipeline/shorten.py#L62), dùng [speech_units](../reviewtrans/core/audio_quality.py#L51) và trung vị số đơn vị lời nói mỗi giây của ít nhất ba WAV cùng giọng và tốc độ trong tập này hoặc tập trước. Nếu chưa có mẫu, ước tính ban đầu là 4,5 đơn vị/giây ở tốc độ 1×. Chỉ lấy kết quả đo WAV thật để quyết định. Kiểm tra tên và thuật ngữ đã lưu, chuỗi số, một số từ phủ định và đơn vị số tiếng Việt. Vẫn có thể bỏ sót lỗi ngữ nghĩa.

### Dùng cùng lịch phát với bộ trộn

[Editor](../reviewtrans/ui/pages/editor.py#L63) và [bộ lọc bảng câu](../reviewtrans/ui/widgets/segment_table.py#L205) dùng lịch phát thực tế. 1,35× chỉ là ngưỡng hiển thị “nhanh”. Quyết định rút gọn căn cứ vào trần tốc độ trong video và mốc `slot_end`.

- Xét các giọng hợp lệ sau lựa chọn xử lý giọng cũ. Vẫn giữ mốc của câu không có giọng để tính khoảng nghỉ. Khi bật `use_gap`, chọn mốc muộn hơn giữa cuối câu và đầu câu kế. Với câu cuối, lấy cuối video thay cho đầu câu kế. Khi tắt, dùng cuối câu.
- Trong `fit`, dùng thời điểm bắt đầu thực tế sau khi tính độ trễ từ câu trước. Tính `tốc độ cần thiết = thời lượng WAV / thời gian còn lại`. Dùng mẫu số tối thiểu 0,1 giây như bộ trộn. So sánh nhu cầu với `max_speed`. Tốc độ thực phát đã bị giới hạn nên so riêng `clip.tempo > max_speed` sẽ bỏ sót. Nếu hết chỗ, báo cả độ trễ thực tế. Thời lượng WAV đã phản ánh tốc độ tạo giọng `audio.speed`.
- Trong `natural`, giữ 1×, kiểm tra chồng âm và tràn cuối video.
- Trong `fit`, tách trễ dây chuyền khỏi câu tự vượt thời gian. Ưu tiên sửa câu gây trễ đầu tiên, tính lại lịch cả tập rồi mới đề nghị rút câu sau.
- So sánh hai lịch cho từng câu, một theo giờ bắt đầu thực tế và một giả sử câu đó bắt đầu đúng giờ. Nếu câu vừa khi bắt đầu đúng giờ thì tìm nguyên nhân ở phía trước. Kiểm tra riêng mốc phụ đề chồng nhau, kể cả khi không câu nào vượt khe riêng. Không tự sửa lời chỉ vì mốc phụ đề sai.
- Ví dụ khe 1,6 giây, trần 1,25× cho phép WAV tối đa 2,0 giây nếu bắt đầu đúng giờ. Với WAV 2,485 giây cần giảm ít nhất 0,485 giây, khoảng 19,5%. Tỷ lệ này hướng dẫn viết gọn, không bảo đảm giảm cùng tỷ lệ số chữ sẽ cho WAV vừa.
- Ca đối chứng với câu 0–1 giây, WAV 1,5 giây, câu sau bắt đầu ở giây 2. Khi tận dụng khoảng nghỉ, Editor báo vừa. Với WAV 1,2 giây trong 1 giây, trần 1,1× và tắt tận dụng khoảng nghỉ, ứng dụng báo vượt khoảng 91 mili giây.

### Nghe thử, áp dụng và trở về bản trước

Cho phép sửa tay hoặc yêu cầu AI viết gọn, giữ nghĩa, tên, số liệu và phủ định. Chỉ tạo âm mẫu khi người dùng yêu cầu. Chạy [run_tts](../reviewtrans/core/pipeline/tts.py#L138) trên bản sao của câu cần sửa với `targets` và `keep_previous=True`. Không lưu bản nháp vào danh sách câu chính. Hiển thị hai bản dịch, thời lượng, hai nút nghe và ảnh hưởng đến câu sau.

Khi duyệt, kiểm tra lại câu, giới hạn phát, giọng thực tế sau kế thừa, khóa TTS và tệp mẫu. Dùng lại đúng WAV vừa nghe nếu vẫn hợp lệ. Lưu văn bản cùng thông tin giọng, đánh dấu cần trộn và xuất lại. Nếu vẫn dài, giữ cảnh báo. Nếu tạo giọng hoặc lưu lỗi, giữ bản trước. Khi hủy, chỉ dọn tệp nháp do lượt đó tạo và không còn ai sử dụng.

Giữ một bản trước cho từng câu trong `segments.json`, gồm văn bản, tên tệp, khóa TTS và thời lượng. Chỉ phục hồi nếu câu vẫn ở phiên bản vừa áp dụng và WAV cũ hợp lệ. [Mốc sao lưu giai đoạn 1](../reviewtrans/core/backups.py#L34) chỉ chứa JSON. Phải giữ cả WAV cũ để phục hồi giọng.

Trong hàng đợi, kiểm tra sau TTS và trước khi trộn. Không thay câu khóa hoặc câu đã đổi từ lúc xin bản ngắn. Chỉ thay khi bản mới qua kiểm tra, có giọng hợp lệ, ngắn hơn và vừa khe. Nếu chưa đạt, giữ nguyên câu và WAV cũ rồi tiếp tục. Khi chạy lại, đối chiếu [dấu vết ngữ cảnh](../reviewtrans/core/context.py#L20) với cả văn bản trước khi tự rút gọn nếu câu vẫn nguyên vẹn. Thay đổi thủ công vẫn làm mất hiệu lực bộ nhớ đệm.

**Điều kiện nghiệm thu.** So sánh cùng 10–20 tập khi tắt và bật từng chế độ. Ghi riêng thời gian dịch và cập nhật ngữ cảnh, thời gian xử lý cả tập, số lần gọi dịch vụ, số WAV tạo lại và số câu gây trễ còn lại. Kiểm tra lời thoại có giữ tên, số liệu, phủ định và chủ thể. Thử lỗi TTS, khóa câu trong khi chờ, hủy, chạy tiếp, hoàn tác và xuất SRT. Mục tiêu thời gian trung bình tăng tối đa 5% cần kiểm chứng riêng cho chế độ tự động.

### Thử nghiệm Piper ngoại tuyến

Dùng video 6 giây, ba câu, giọng Ngọc Huyền New, tốc độ tạo giọng 1×, chế độ `fit`, trần 1,25×. Câu 2 từ giây 2 đến 3,3 và được tận dụng khoảng nghỉ đến giây 3,6. Câu 1 khóa. Bản rút gọn được soạn sẵn để đo thời lượng, không qua API dịch.

| Bản dịch câu 2 | WAV | Tốc độ phát | Kết thúc câu 2 | Bắt đầu câu 3 |
| --- | ---: | ---: | ---: | ---: |
| Anh nhất định phải rời khỏi nơi này ngay lập tức. | 2,485 s | 1,25× | 3,988 s | 3,988 s |
| Anh phải đi ngay. | 1,173 s | 1× | 3,173 s | 3,600 s |

WAV được đo trực tiếp, mốc phát lấy từ lịch trộn. Chỉ gọi thêm Piper một lần cho câu 2, giữ nguyên hai câu còn lại. Xuất được video 6 giây với SRT mới. Khôi phục thủ công dữ liệu câu 2 trên project thử dùng lại đúng WAV cũ. Đây là phép thử khả thi qua các hàm hiện có. Chưa có giao diện duyệt hoặc hoàn tác cho tính năng này.

## Thứ tự triển khai và tiêu chí kiểm thử

| Đợt | Kiểm tra trước khi chuyển tiếp |
| --- | --- |
| 1. Độ mới của bản trộn | Sau khi thử lại, video phải phát âm 880 Hz và SRT phải chứa bản dịch mới. Khi không sửa gì, không trộn lại. Thử thêm đổi mốc, đổi nhạc, thiếu bản trộn và dừng rồi tiếp tục. |
| 2. Quy tắc và bảng QC | Chạy lô mẫu bên dưới từ Project, Editor theo từng tập và Hàng đợi. Sửa từ dòng báo lỗi khi bộ lọc đang che câu, quét lại lô, kiểm tra không ghi dữ liệu khi chỉ quét. |
| 3. Rút gọn và xuất lại (2.3) | Thử nghe, hủy, lỗi tạo giọng, duyệt, câu vẫn dài và trở lại bản trước. Kiểm tra cả `fit`, `natural`, khoảng nghỉ và câu cuối. Đóng rồi mở lại project để đối chiếu nội dung đã lưu, WAV, SRT, đường dẫn và thời lượng từng tập. |
| 4. Tự sửa bằng AI (2.2, tạm gác) | Thử bộ câu mẫu, phản hồi sai mã, hết hạn mức, khóa câu trong lúc chờ, tách hoặc xóa câu, đổi tập và phản hồi muộn. Mọi bản sửa hợp lệ của câu chưa khóa được áp dụng trước TTS, không chờ duyệt. |

**Lô nghiệm thu 2.1 đề xuất** — Dùng hướng dịch Trung → Việt, xuất trực tiếp sau khi đã chuẩn bị dữ liệu. Các tập dài 10 giây và có nguồn hợp lệ trừ D. Các câu ngoài mô tả đều đạt. Mọi mốc dưới đây tính bằng giây.

| Tập | Dữ liệu | Kết quả mong đợi |
| --- | --- | --- |
| A | Bản dịch và WAV hợp lệ | Không có lỗi hay cảnh báo. |
| B | Tắt lồng tiếng. Câu 1 ở 0–2 chưa dịch, câu 2 ở 1,5–3 còn chữ Hán ngoài thuật ngữ, câu 3 ở 9–11 | 1 chưa dịch, 1 còn chữ nguồn, 2 câu chồng thời gian, 1 ngoài video, 0 thiếu giọng. |
| C | Bật lồng tiếng. Câu 1 thiếu WAV, câu 2 sai khóa. Câu 3 ở 5–6 có WAV 1,8 giây, trần 1,2×, tắt tận dụng khoảng nghỉ và không có câu sau | 1 thiếu giọng, 1 giọng cũ, 1 vượt trần. |
| D | Thiếu video nguồn, các dữ liệu khác hợp lệ | Chặn riêng tập D. |

Tổng dự kiến gồm **8 cảnh báo trên 6 câu và 1 lỗi cấp tập**. Sau khi sửa B và C, quét lại cả lô chỉ còn lỗi của D. Bổ sung ca đích không dùng được, ổ đĩa gần đầy, thư mục cache khác ổ xuất, hai tập trùng tên và project có JSON hỏng.

**Mức kiểm chứng hiện tại** — 171 kiểm thử có sẵn trong 14 tệp đạt sau 88,36 giây. Gồm nhóm giai đoạn 1, xem trước và hàng đợi, chất lượng TTS, thời lượng, ngữ cảnh, tùy chọn xuất và hạn mức API. Các phép đo FFmpeg, Piper và thời gian kiểm tra WAV dùng dữ liệu tạm. Lô A–D và bộ câu rà soát AI là kịch bản dành cho lúc triển khai. Chưa chạy lại toàn bộ kiểm thử, chưa gọi API dịch thật hoặc đánh giá chất lượng dịch trên phim. Khi hoàn thành giai đoạn 2, chạy lại toàn bộ cùng quy trình nhiều tập trong [kế hoạch](ke-hoach-sua-loi-va-toi-uu.md).
