# Hướng dẫn sử dụng ReviewTrans Studio

**ASR tiếng Trung:** app hỗ trợ Paraformer-zh + FSMN-VAD + CT-Punc để lấy SRT,
ưu tiên khi chọn bộ nhận dạng Tự động và ngôn ngữ gốc tiếng Trung.
Xem [cài đặt, cách chọn engine và giới hạn](asr-paraformer.md).

ReviewTrans Studio dịch, lồng tiếng và chèn phụ đề tự động cho video review phim / video thuyết minh.
Tài liệu này đi qua toàn bộ tính năng, ảnh minh hoạ lấy từ project mẫu **bomnguyentu** (video giải thích bom
nguyên tử, tiếng Trung → tiếng Việt, 375 câu).

**Mục lục**

1. [Cài đặt](#1-cài-đặt)
2. [Chuẩn bị lần đầu](#2-chuẩn-bị-lần-đầu)
3. [Providers: dịch và lồng tiếng](#3-providers-dịch-và-lồng-tiếng)
4. [Project và video](#4-project-và-video)
5. [Ngữ cảnh chung](#5-ngữ-cảnh-chung)
6. [Cấu hình project](#6-cấu-hình-project)
7. [Editor](#7-editor)
8. [Quy trình xử lý một video](#8-quy-trình-xử-lý-một-video)
9. [Hàng đợi](#9-hàng-đợi)
10. [Mẫu phụ đề trong Editor](#10-mẫu-phụ-đề-trong-editor)
11. [Tài nguyên](#11-tài-nguyên)
12. [Công cụ: ghép video](#12-công-cụ-ghép-video)
13. [Cài đặt chung](#13-cài-đặt-chung)
14. [Phím tắt](#14-phím-tắt)
15. [Câu hỏi thường gặp và xử lý lỗi](#15-câu-hỏi-thường-gặp-và-xử-lý-lỗi)

---

## 1. Cài đặt

Có hai bản, tải ở mục **Releases** của repo:

| Bản | Cách dùng |
|---|---|
| `ReviewTrans-x.y.z-setup.exe` | Chạy file và bấm Next. Không cần quyền admin; app được cài vào `%LOCALAPPDATA%\Programs\ReviewTrans`, có shortcut ở Start Menu. Cài bản mới đè lên bản cũ, cài đặt và project được giữ nguyên. |
| `ReviewTrans-x.y.z-portable.zip` | Giải nén ra đâu cũng được, chạy `ReviewTrans.exe`. Mọi dữ liệu (cài đặt, project, model) nằm trong thư mục `data\` cạnh exe, nên mang cả thư mục sang máy khác vẫn dùng được. |

Chạy từ mã nguồn:

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

> Bản cài đặt đã kèm sẵn FFmpeg và libmpv. Khi chạy từ mã nguồn thì tải chúng ở trang **Tài nguyên** (mục 11).

## 2. Chuẩn bị lần đầu

Làm theo thứ tự dưới đây là dùng được ngay:

1. **Tài nguyên**: kiểm tra FFmpeg, libmpv và cài **Paraformer-zh + FSMN-VAD + CT-Punc**.
2. **Providers**: thêm provider dịch (ví dụ API kiểu OpenAI) và provider lồng tiếng, bấm **Kiểm tra kết nối**,
   rồi **Đặt mặc định**.
3. **Project**: tạo project, thêm video.
4. **Editor**: bấm **Chạy tất cả ▾ → Chạy tất cả bước còn thiếu**, xem lại kết quả rồi **Xuất video**.

Nếu đã dùng bản cũ, cấu hình cũ (API key Gemini/OpenAI, vBee, Custom TTS) được tự chuyển thành provider khi mở app lần đầu.

## 3. Providers: dịch và lồng tiếng

Trang **Providers** chứa các cấu hình kết nối dùng chung cho mọi project. Mỗi cấu hình là một *profile*; có thể
tạo nhiều profile cùng loại (ví dụ hai server kiểu OpenAI khác nhau). Profile có dấu ★ là **mặc định**.

![Providers — dịch](images/14-providers-dich.png)

**Các loại provider dịch**

| Loại | Ghi chú |
|---|---|
| Google Translate | Không cần key (endpoint web miễn phí). Có key Google Cloud thì dùng Cloud Translation v2, ổn định hơn. |
| Microsoft Translator | Không cần key (token miễn phí của Edge). Có key Azure thì điền key và Region. |
| API kiểu OpenAI | OpenAI, DeepSeek, OpenRouter, Groq, LM Studio, Ollama… Điền **Base URL** (thường kết thúc bằng `/v1`), key và model. |
| API kiểu Gemini | Google AI Studio hoặc proxy tương thích. |
| Anthropic (Claude) | Để trống Base URL để dùng API chính thức. |

- **API key**: mỗi dòng một key. App xoay vòng các key; các key Gemini cùng project dùng chung quota,
  thêm key không làm tăng RPM của project.
- **Khoảng cách gọi API** (trong **Tuỳ chọn** của API dịch): từ 0 đến 60 giây, mặc định **5 giây**
  (khoảng 12 request/phút), phù hợp khi model giới hạn 15 RPM. Tính từ lúc bắt đầu request trước;
  nếu API trả lời lâu hơn khoảng này thì không phải chờ thêm đủ 5 giây. Nhập **0** để tắt giãn request.
  App dùng chung lịch chờ cho dịch, gọi lại, chia batch, kiểm tra kết nối và cập nhật ngữ cảnh cùng
  profile/model, kể cả khi chuyển video trong hàng đợi. Cấu hình cũ chưa có mục này cũng dùng 5 giây.
  Khi gặp 429, app ưu tiên thời gian chờ API yêu cầu (Retry-After/RetryInfo), kết hợp chờ tăng dần
  5, 10, 20 giây; tối đa 3 lần thử tính cả lần đầu. Hết quota ngày thì dừng ngay. Có thể dừng tác vụ
  trong lúc chờ; các câu đã dịch vẫn được lưu. Giới hạn này chỉ áp dụng trong một lần chạy app;
  các profile khác và ứng dụng/máy khác dùng chung quota cần được tính thêm khi chọn thời gian chờ.
- **Tải danh sách model**: lấy danh sách model từ server rồi chọn, không phải gõ tay.
- **Kiểm tra kết nối**: dịch thử “你好，世界” để xác nhận cấu hình đúng.
- Chỉ các provider LLM (OpenAI/Gemini/Anthropic) mới **dùng ngữ cảnh chung** và **tự cập nhật ngữ cảnh**.
  Google/Microsoft chỉ áp glossary bằng cách thay thuật ngữ trực tiếp vào câu gốc.

![Providers — lồng tiếng](images/15-providers-tts.png)

**Các loại provider lồng tiếng (TTS)**

| Loại | Ghi chú |
|---|---|
| Edge TTS | Miễn phí, không cần key. Ví dụ giọng: `vi-VN-HoaiMyNeural`, `vi-VN-NamMinhNeural`. |
| vBee | Điền token vào ô API key, App ID ở phần Tuỳ chọn. |
| API kiểu OpenAI (`/v1/audio/speech`) | OpenAI hoặc server TTS tự host. App tự đọc danh sách giọng (`GET /v1/voices`) và model (`GET /v1/models`) nếu server có. Bấm **Chọn giọng…** để chọn. |
| Custom API (bản cũ) | Tương thích API TTS của bản cũ. |

Mục **Tuỳ chọn** của TTS:

- **Định dạng**: nên để `wav`.
- **Số luồng**: số câu được tạo song song. Server yếu thì để 1.
- **Chỉ dẫn giọng đọc**: dùng cho model `gpt-4o-mini-tts`.

## 4. Project và video

Một **project** tương ứng một bộ phim hoặc một series. Project chứa nhiều video xếp theo thứ tự tập, và các video
dùng chung ngữ cảnh dịch.

![Danh sách video của project](images/01-project-videos.png)

- **Tạo mới**: đặt tên project. Thư mục project được tạo trong `%USERPROFILE%\ReviewTrans Projects`
  (bản portable: `data\projects`; đổi được ở Cài đặt).
- **Mở…**: mở một thư mục project có sẵn, ví dụ project được chép từ máy khác.
- **Thêm video…** hoặc **kéo thả file video** vào bảng. Video được sắp xếp theo tên tự nhiên (Tập 2 đứng trước Tập 10).
- **▲ ▼**: đổi thứ tự tập. Thứ tự này quyết định thứ tự cập nhật ngữ cảnh khi chạy hàng loạt.
- Tích ô **Chọn** ở từng dòng để chọn các video cần xử lý; **Chọn tất cả** (Ctrl+A) chọn toàn bộ, **Bỏ chọn** bỏ các ô đã tích.
- Nút **Xoá** bỏ các video đã chọn khỏi project và dọn dữ liệu dịch/lồng tiếng ở nền. File video gốc được giữ nguyên.
- Các cột **Nhận dạng / Dịch / Lồng tiếng / Trộn âm / Xuất video** cho biết trạng thái từng bước:
  `● xong`, `◐ cũ` (cần chạy lại vì dữ liệu đã đổi), `✕ lỗi` (rê chuột để xem lỗi), `○` chưa chạy.
- **Chạy hàng loạt**: tích các bước cần chạy, chọn **Chạy video đã chọn** hoặc **Chạy tất cả video**.
  Để tích **Chỉ phần còn thiếu** thì những câu đã dịch hoặc đã lồng tiếng sẽ không làm lại.

Thư mục project lưu `project.json`, `context.json`, `videos\…` và `output\`. Khi sao lưu, hãy giữ cả video nguồn
và thư viện mẫu nếu project dùng ảnh từ thư viện.

### Dùng lại cài đặt hàng loạt cho nhiều project

1. Trong **Project → Chạy hàng loạt → Cài đặt chung…**, chỉnh âm thanh gốc, phụ đề, layer và xuất video.
   Ở tab **Cài đặt Layer**, chọn tỷ lệ khung xem trước phù hợp với video. Bật **Áp dụng layer chung**
   nếu muốn dùng bộ layer này thay cho layer riêng của từng video.
   Ở tab **Xuất video**, tích **Lưu cấu hình xuất riêng cho project và mẫu này** để lưu cả cách nén.
   Nếu bỏ tích, ứng dụng lấy cấu hình xuất chung lúc đưa các tập vào hàng đợi. Mẫu cũ giữ cách hoạt động này.
2. Chọn **Lưu mẫu mới…**, đặt tên dễ nhận biết như “Phim dọc 9:16”. Ứng dụng sao chép ảnh và logo vào thư viện.
3. Tích **Mặc định cho project mới**. Mẫu mặc định có dấu ★. Chọn **Lưu và dùng khi chạy** để áp dụng cho project hiện tại.
4. Ở project chưa có cấu hình, tích **Áp dụng cài đặt chung** để nạp bản sao của mẫu mặc định.
   Kiểm tra tóm tắt và cảnh báo tỷ lệ trước khi chạy. Bỏ tích rồi bật lại sẽ khôi phục bản riêng của project.

**Lưu và dùng khi chạy** chỉ thay đổi project đang mở. Để thay đổi mẫu cho các project sau, chọn **Cập nhật mẫu**.
Trong **Quản lý**, bạn có thể nạp lại bản đã lưu, đổi tên, nhân bản hoặc xóa mẫu. Thay đổi thư viện và lựa chọn
mặc định được lưu ngay, kể cả khi bấm **Hủy** để bỏ thay đổi của project. Xóa mẫu vẫn giữ ảnh cho project cũ.

Thư viện nằm trong `batch_presets` ở thư mục dữ liệu ứng dụng, gồm `presets.json` và `assets\`.
Nếu chuyển máy, sao chép cả thư viện và kiểm tra lại đường dẫn ảnh của project cũ.

## 5. Ngữ cảnh chung

Ngữ cảnh giúp bản dịch nhất quán giữa các tập: tên nhân vật, cách xưng hô, thuật ngữ. Ngữ cảnh được đưa vào
prompt mỗi khi dịch bằng LLM.

![Ngữ cảnh chung](images/02-project-context.png)

- **Thể loại / giọng văn**: ví dụ “phong cách giải thích khoa học phổ thông, giọng thân thiện”.
- **Thông tin cốt lõi / quan hệ đã xác lập**: giữ các sự kiện nền tảng xuyên suốt bộ phim.
- **Tóm tắt diễn biến gần đây**: LLM cập nhật sau mỗi video. Nếu quá dài, ứng dụng yêu cầu viết gọn lại bằng
  câu hoàn chỉnh; không cắt chuỗi giữa từ hoặc giữa câu để đạt giới hạn.
- **Nhân vật**: tên gốc → tên dịch, giới tính, vai trò, **cách xưng hô** (ví dụ “gọi A là sư phụ, tự xưng đệ tử”),
  và **giọng TTS riêng** cho nhân vật đó.
- **Thuật ngữ (glossary)**: gốc → dịch, kèm ghi chú. Mục chữ xanh là do LLM tự thêm.
- **Khoá**: tích ô này thì LLM không được sửa mục đó nữa. Mục bạn tự thêm được khoá sẵn.
- **Nhật ký cập nhật tự động**: xem LLM đã thêm/sửa gì sau mỗi video.
- **Đề xuất sửa**: AI tự thêm mục mới khi có câu nguồn làm căn cứ. Với tên/cách dịch đã có, ứng dụng giữ
  nguyên giá trị đang dùng và đưa thay đổi vào danh sách đề xuất. Chọn mục để xem giá trị trước/sau và
  câu nguồn, rồi áp dụng hoặc bỏ đề xuất. Mục đã khoá hoặc đã sửa tiếp sẽ không bị đề xuất cũ ghi đè.

Chỉnh tay được gộp theo từng trường để giữ thông tin tác vụ nền vừa bổ sung. Ngữ cảnh có phiên bản theo tập:
chạy lại nội dung không đổi không gọi cập nhật thêm; sửa tập cũ không kéo tóm tắt chung lùi về tập đó.
Khi chạy lại các tập sau, ứng dụng xét lại phiên bản ngữ cảnh của tập trước nếu nội dung đã thay đổi.

Khi dịch, ứng dụng gửi thông tin cốt lõi, nhân vật/thuật ngữ liên quan, người nói đã xác định và các câu lân cận.
Chỉ dẫn riêng điều khiển nội dung và văn phong; định dạng JSON và ID câu do ứng dụng quản lý. Phản hồi thiếu,
trùng ID hoặc bị API cắt đầu ra sẽ không được lưu vào câu phụ đề. Phần xuống dòng giữ nguyên từ tiếng Việt;
không tự chuyển phần cuối của một câu sang câu phụ đề kế tiếp.

> Tự cập nhật ngữ cảnh chỉ chạy khi provider dịch (hoặc “LLM cập nhật ngữ cảnh” trong Cấu hình project) là LLM.

## 6. Cấu hình project

![Cấu hình project](images/03-project-settings.png)

- **Ngôn ngữ gốc / Dịch sang**, **Thư mục xuất** (mặc định `<project>\output`).
- **Dịch → Provider · model**: provider dùng cho cả project. Chọn “Mặc định (…)” để đi theo provider mặc định ở
  trang Providers. Ô model để trống thì dùng model của provider; nút ⟳ tải danh sách model từ API.
  Dòng **Đang dùng: …** cho biết giá trị thực tế và nó lấy từ đâu.
- **LLM cập nhật ngữ cảnh**: có thể dùng một LLM khác cho việc cập nhật ngữ cảnh, ví dụ dịch bằng Google nhưng
  cập nhật ngữ cảnh bằng Gemini.
- **Tự rút gọn câu quá dài sau khi tạo giọng** mặc định tắt. Nếu muốn chạy tự động, bật tùy chọn này và
  **Tự cập nhật ngữ cảnh sau mỗi video** trước khi dịch. Trong hàng đợi, chọn cả **Cập nhật ngữ cảnh** và
  **Lồng tiếng**. Ứng dụng xin bản ngắn trong lượt cập nhật ngữ cảnh sẵn có, không gửi thêm chỉ dẫn chung
  của project vào lượt này. Nếu dùng lại ngữ cảnh đã lưu, ứng dụng không gọi bù để xin bản ngắn.
  Xem [điều kiện áp dụng và cách hoàn tác](#rút-gọn-câu-thoại).
- **Chỉ dẫn thêm**: yêu cầu riêng cho LLM, ví dụ “giữ nguyên tên chiêu thức Hán Việt”.
- **Lồng tiếng → Provider · giọng**, **Model Whisper**.

**Thứ tự ưu tiên provider: video > project > mặc định.** Mỗi video có thể dùng provider riêng (tab Provider trong
Editor, xem 7.8). Cấp nào để “kế thừa” thì lấy giá trị ở cấp trên.

## 7. Editor

Editor là nơi xem, sửa và dựng từng video.

![Editor](images/04-editor.png)

Bố cục gồm:

- **Thanh trên cùng**: chọn video, thông tin provider đang dùng, các nút chạy từng bước.
- **Bên trái**: bảng câu thoại.
- **Ở giữa**: khung phát.
- **Bên phải**: inspector, gồm 6 tab.
- **Dưới cùng**: timeline.

Có thể kéo các đường chia giữa các khung; kích thước được nhớ cho lần mở sau.

### 7.1 Thanh trên cùng

![Thanh trên cùng](images/05-editor-topbar.png)

- **◀ Video ▶**: chuyển video trong project.
- **Dịch: … | TTS: …**: provider và model/giọng mà video này đang dùng. Bấm vào để mở tab Provider.
- **Nhận dạng / Dịch / Lồng tiếng / Trộn âm / Xuất video**: chạy từng bước cho video hiện tại (việc được đưa vào
  Hàng đợi). Vạch màu dưới mỗi nút là trạng thái bước đó: xanh lá = xong, cam = cần chạy lại, đỏ = lỗi, xám = chưa chạy.
- **Chạy tất cả ▾**:

  ![Menu chạy tất cả](images/05b-run-all-menu.png)

  - *Chạy tất cả bước còn thiếu*: nhận dạng (nếu chưa có câu) → dịch → cập nhật ngữ cảnh → lồng tiếng → trộn âm → xuất.
  - *Dịch lại toàn bộ*: dịch đè mọi câu, trừ câu đã khoá.
  - *Tạo lại toàn bộ lồng tiếng*.
  - *Cập nhật ngữ cảnh project từ video này*.
  - *Xuất thử 15 giây từ vị trí phát*: xuất nhanh một đoạn ngắn để kiểm tra phụ đề, layer và âm thanh đúng như bản cuối.
  - *Lưu style + layer + âm thanh làm mẫu project*: video thêm sau sẽ dùng mẫu này.
  - *Áp style + layer + âm thanh cho mọi video khác*.

### 7.2 Bảng câu thoại

![Bảng câu thoại](images/07-editor-segments.png)

- Nhấp một câu để nhảy tới câu đó. **Nhấp đúp** vào ô Bắt đầu/Kết thúc/Câu gốc/Bản dịch để sửa trực tiếp
  (thời gian nhập dạng `0:09.10` hoặc `9.1`).
- Ô tìm kiếm phía trên lọc theo câu gốc và bản dịch.
- Cột **TTS** hiển thị `✓` khi giọng vừa khung, `—` khi thiếu giọng và `cũ` khi cần tạo lại.
  `nhanh` nghĩa là phát trên 1,35× nhưng vẫn vừa. `dài` nghĩa là bản thân câu vượt khung.
  `trễ` nghĩa là câu bị đẩy lùi do câu trước. Nếu thấy `chồng`, kiểm tra mốc thời gian phụ đề.
- Bản dịch trống hiện chữ đỏ.
- **Chuột phải** để mở menu thao tác (chọn nhiều câu bằng Ctrl/Shift):

  ![Menu chuột phải](images/07b-segment-menu.png)

  - *Tách câu tại vị trí phát*: đặt đầu phát vào giữa câu rồi chọn; câu gốc và bản dịch được cắt theo tỉ lệ.
  - *Gộp các câu đã chọn*, *Thêm câu sau*, *Xoá câu* (hoặc phím Delete).
  - *Khoá / mở khoá bản dịch*: câu đã khoá không bị dịch đè khi chạy lại.

### 7.3 Khung phát

- Phụ đề, layer ảnh/chữ và vùng che được vẽ trực tiếp lên video, giống với bản xuất. Vùng che trong khung phát là
  làm mờ xấp xỉ; muốn xem chính xác thì dùng *Xuất thử 15 giây*.
- **Phát/dừng**: Space. **Câu trước/sau**: Ctrl+← / Ctrl+→.
- **Phụ đề / Lồng tiếng**: bật/tắt phụ đề và lồng tiếng **trong video xuất**.
- **Nghe: bản trộn / âm gốc**:
  - *Bản trộn* là âm gốc đã chỉnh (giảm hoặc tắt), cộng lồng tiếng và nhạc nền, giống hệt khi xuất. Mỗi khi đổi
    âm lượng hoặc track, app tự trộn lại bản nghe thử sau khoảng 1 giây. Lần đầu mở một video dài có thể mất vài chục giây.
  - *Âm gốc* là âm thanh gốc chưa chỉnh.
- **Hiện câu gốc**: hiện câu gốc thay cho bản dịch trên khung phát.
- Dòng chữ nhỏ dưới player cho biết đang dùng player nào (libmpv hay Qt) và trạng thái bản trộn.

### 7.4 Timeline

![Timeline](images/06-editor-timeline.png)

- Các track từ trên xuống: **layer** (mỗi layer một hàng), **Phụ đề**, **Lồng tiếng**, **Âm gốc** (sóng âm hiện
  sau khi nhận dạng), **Nhạc nền**, **Video**.
- Biểu tượng mắt/loa ở đầu track dùng để bật/tắt track đó (với layer là bật/tắt từng layer).
- **Nhấp** vào thước đo để tua, **kéo** thước đo để lướt.
- **Kéo khối phụ đề** để dời câu; **kéo mép khối** để đổi thời điểm bắt đầu/kết thúc. Khối layer kéo được tương tự.
- Khối lồng tiếng ghi `x1.30` khi phát ở tốc độ 1,3×. Màu đỏ đánh dấu câu dài, màu cam báo trễ hoặc chồng mốc.
- **Ctrl + lăn chuột** để phóng to/thu nhỏ, lăn chuột để cuộn ngang. **Vừa khung** để xem toàn bộ video.

### 7.5 Tab Câu

![Tab Câu](images/08-tab-cau.png)

Chi tiết câu đang chọn: thời gian chính xác đến mili giây, câu gốc, bản dịch, **người nói** (khớp với nhân vật
trong ngữ cảnh để dùng giọng riêng của nhân vật), **giọng riêng** cho câu này, và thông tin lồng tiếng
(độ dài, tốc độ phát). Các nút:

- **Dịch lại**: dịch lại chỉ câu này, có dùng ngữ cảnh.
- **Lồng tiếng lại**: tạo lại lồng tiếng câu này rồi phát nghe luôn.
- **Nghe**: phát file lồng tiếng của câu.
- **Khoá/Mở**.

**Thứ tự chọn giọng của một câu**: giọng riêng của câu > giọng của nhân vật (theo người nói) > giọng của video/project >
giọng mặc định của provider.

#### Rút gọn câu thoại

1. Chọn bộ lọc **Câu cần rút gọn** để xem câu chưa khóa vẫn vượt khung trên 0,05 giây sau khi đã tính
   khoảng nghỉ và giới hạn tăng tốc. Nếu đang xem câu bị trễ, nhấn **Tới câu gây trễ** để về nguyên nhân.
2. Trong tab **Câu**, nhấn **Rút gọn…** hoặc nhấp phải vào một dòng. Sửa bản dịch và chọn **Tạo giọng thử**.
   So sánh hai bản bằng nút nghe, thời lượng WAV, tốc độ phát và độ trễ của câu sau.
3. Chọn **Áp dụng** để dùng ngay WAV vừa thử. Chọn **Hủy** để giữ nguyên bản đang dùng.
   Nếu chủ động áp dụng một bản vẫn dài, cảnh báo sẽ còn hiển thị.
4. Lọc **Đã rút gọn** và chọn **Hoàn tác rút gọn** để lấy lại bản dịch và WAV trước đó.
   Mỗi câu lưu một bản trước, kể cả khi mở lại project. Cần giữ tệp WAV cũ, nội dung câu, mốc và giọng tương ứng.
   Sau khi sửa hoặc hoàn tác, trộn và xuất lại để cập nhật video và SRT.

Khi bật tự động, ứng dụng dùng bản ngắn dự phòng chỉ khi giọng thực tế vượt khung. Mỗi câu chưa khóa được
thử tối đa một bản ngắn, trước bước trộn âm. Nếu thiếu phương án, giọng thử lỗi hoặc vẫn quá dài, ứng dụng
giữ bản hiện tại và tiếp tục. Không cắt đuôi âm thanh hay sửa câu chỉ vì bị câu trước đẩy trễ.

Rút gọn có thể tăng số token trong lượt cập nhật ngữ cảnh. Piper chạy cục bộ. TTS trực tuyến có thể tính phí
cho từng giọng thử, kể cả khi bản thử không được dùng. Bộ kiểm tra cục bộ chỉ phát hiện được một số thay đổi
về tên, số liệu và phủ định. Nên kiểm tra các câu quan trọng và khóa những câu cần giữ nguyên.

### 7.6 Tab Phụ đề

![Tab Phụ đề](images/09-tab-phude.png)

- **Preset**: chọn một preset rồi bấm **Áp**; **Lưu preset** để lưu style hiện tại.
- **Chữ**: font, cỡ chữ (tính theo video 1080p, tự co giãn theo độ phân giải thật), đậm, nghiêng, VIẾT HOA, màu chữ.
- **Viền và bóng**: màu và độ dày viền, độ lệch/màu/độ đậm của bóng.
- **Hộp nền**: hộp màu phía sau chữ, chỉnh được màu, độ đục và đệm.
- **Vị trí**: dưới/giữa/trên, lề dọc, lề ngang, số ký tự tối đa mỗi dòng (“Tự động” = tự xuống dòng theo độ rộng).

### 7.7 Tab Layer

![Layer vùng che](images/10-editor-layer.png)

Ba loại layer:

- **Ảnh**: logo, watermark (PNG trong suốt), chỉnh được độ đục, có thể giữ tỉ lệ ảnh.
- **Chữ**: tiêu đề, tên kênh…; có font, màu, viền và nền riêng.
- **Vùng che**: *Làm mờ*, *Pixel hoá* hoặc *Tô màu đặc*, dùng để che chữ cứng, logo của video gốc.
  Nút **Che phụ đề gốc (dải dưới)** tạo nhanh một vùng làm mờ 15% phía dưới khung hình.

Cách chỉnh:

- **Kéo layer trực tiếp trên khung phát** để di chuyển; kéo 8 ô vuông ở viền để đổi kích thước.
- Chỉnh số chính xác (vị trí, kích thước theo % khung hình, thời gian) ở form bên phải.
  Nút **⇤/⇥ tại đầu phát** đặt thời điểm bắt đầu/kết thúc bằng vị trí đang phát. Tích **Tới hết video** để layer kéo dài tới cuối.
- Trong danh sách layer, layer ở trên cùng được vẽ đè lên trên. **▲ ▼** đổi thứ tự, có nút nhân bản và xoá. Bỏ tích để tạm ẩn layer.
- Phụ đề luôn nằm trên mọi layer.

### 7.8 Tab Âm thanh, Video, Provider

| Âm thanh | Video | Provider |
|---|---|---|
| ![Tab Âm thanh](images/11-tab-amthanh.png) | ![Tab Video](images/12-tab-video.png) | ![Tab Provider](images/13-tab-provider.png) |

**Âm thanh**

- *Âm thanh gốc*:
  - Chế độ **Giảm khi có lồng tiếng** (âm gốc tự nhỏ lại trong lúc có lồng tiếng), **Giữ nguyên** hoặc **Tắt hẳn**.
  - **Âm lượng** chung và **mức giảm khi có lồng tiếng**.
- *Lồng tiếng*:
  - Âm lượng, **tốc độ đọc** (gửi cho TTS nên đổi thì phải lồng tiếng lại), **cao độ**.
  - **Khớp thời gian**: *Tăng tốc cho vừa khung câu* hoặc *Giữ tốc độ tự nhiên*.
  - **Tận dụng khoảng lặng tới câu sau**: dùng thêm khoảng trống trước câu kế tiếp, nên ít phải tăng tốc hơn.
  - **Tăng tốc tối đa**.
- *Nhạc nền*: file nhạc (tự lặp tới hết video) và âm lượng.

Đổi âm lượng hay chế độ chỉ cần trộn lại (nhanh), không phải lồng tiếng lại.

**Video**

- Tên video, file nguồn (đổi được nếu file bị di chuyển).
- *Lấy câu thoại*: **Whisper** (nhận dạng giọng nói) hoặc **file SRT có sẵn**.
- Ngôn ngữ gốc, model Whisper riêng cho video.
- **Lật ngang video** (giảm khả năng bị quét trùng nội dung).
- Mở file hoặc thư mục đã xuất, **Xuất SRT…** (bản dịch hoặc câu gốc).

**Provider**: provider dịch + model và provider TTS + giọng **riêng cho video này**. Chọn “Theo project (…)” để
kế thừa. Đổi provider hoặc giọng TTS thì các câu chuyển sang trạng thái `cũ` ở cột TTS, cần lồng tiếng lại.

## 8. Quy trình xử lý một video

1. **Thêm video** vào project (mục 4).
2. **Nhận dạng**: Whisper tạo câu thoại từ âm thanh. Nếu đã có phụ đề, chọn *Dùng file SRT có sẵn* ở tab Video
   rồi bấm Nhận dạng để nạp file.
3. **Dịch** (tự cập nhật ngữ cảnh ngay sau đó): xem lại bảng câu, sửa những câu dịch chưa hay, khoá câu đã ưng ý.
4. **Lồng tiếng**. Lọc **Câu cần rút gọn** để xem những câu còn quá dài sau khi tạo giọng.
5. Chỉnh **phụ đề, layer, âm thanh**; nghe thử bằng chế độ *Nghe: bản trộn*; *Xuất thử 15 giây* để kiểm tra.
6. Bấm **QC** để kiểm tra, mở câu cần chỉnh và kiểm tra lại.
7. **Xuất video** tạo video MP4 hoặc MKV cùng file `.srt` trong thư mục xuất của project.

Mỗi bước được lưu lại (cache). Sửa một câu chỉ làm câu đó phải chạy lại; các bước sau được đánh dấu `cần chạy lại`
(vạch cam) để bạn biết cần làm gì tiếp.

### Kiểm tra trước khi xuất

Trong **Editor**, nút **QC** bên cạnh bộ lọc câu kiểm tra tập đang mở. Trong **Project** hoặc **Hàng đợi**,
chọn các tập rồi bấm **QC**. Nếu không chọn tập nào, ứng dụng kiểm tra toàn project đang mở.
Khi chạy theo lô, bảng dùng cài đặt xuất chung của project nếu đã bật.

- Lọc theo tập hoặc loại vấn đề để xem số lượng. Một câu có thể có nhiều cảnh báo.
- Nhấp một dòng để mở đúng tập và câu. Bảng QC thu nhỏ để bạn chỉnh trong Editor.
  Mở lại cửa sổ QC đã thu nhỏ và chọn **Kiểm tra lại cả lô** để giữ phạm vi ban đầu.
- **Dừng xuất** báo vấn đề cần sửa ở tập đó. **Cảnh báo** cho phép xuất tiếp.
  Nếu tắt lồng tiếng, bảng bỏ qua kiểm tra giọng. Tắt phụ đề trên hình vẫn tạo SRT khi xuất đầy đủ.
- QC kiểm tra bản đang lưu, kể cả những câu còn chờ dịch hoặc tạo giọng. Kiểm tra từng WAV chạy nền,
  không gửi câu tới API và không tạo lại âm thanh. Dung lượng chỉ là ước tính, đặc biệt khi dùng CRF/CQ.

Khi xuất, ứng dụng tự kiểm tra nhanh và ghi kết quả vào nhật ký nếu có vấn đề.
Khi thử lại bước xuất, ứng dụng trộn lại nếu đầu vào đã đổi hoặc bản trộn cũ không còn hợp lệ.

## 9. Hàng đợi

Nhận dạng dùng VAD để phát hiện vùng lời nói và căn mốc từng từ về thời gian video gốc,
tránh kéo phụ đề qua khoảng lặng. Model VAD nhỏ được tải tự động khi cần.
Khi dịch, ứng dụng gửi kèm thời lượng câu để ưu tiên cách diễn đạt ngắn vừa thời gian đọc.

Lồng tiếng kiểm tra cả file mới và cache: voice gần im lặng hoặc ngắn bất thường so với nội dung
được tạo lại tối đa 3 lần. Nếu vẫn không đạt, ứng dụng báo lỗi câu đó và giữ kết quả cũ;
không đánh dấu hoàn thành. Kiểm tra này phát hiện thời lượng và năng lượng bất thường,
không bảo đảm nhận biết mọi trường hợp TTS đọc sai hoặc thiếu một từ.
Nhật ký trộn âm báo câu bị chồng tiếng. Nếu giọng vượt cuối video, bản xuất đầy đủ giữ khung hình cuối để phát hết lời.
Hãy dịch gọn hoặc điều chỉnh tốc độ cho các câu được báo.

Với video đã xử lý bằng phiên bản cũ, chạy một lượt mới từ **Nhận dạng → Dịch → Lồng tiếng → Trộn âm → Xuất video**
để thay mốc thời gian và âm thanh cũ. Các file video đã xuất trước đó không tự thay đổi.

![Hàng đợi](images/20-queue.png)

*Ảnh minh hoạ: dòng thứ hai là job ví dụ.*

- Mọi việc chạy nền đều nằm ở đây, **lần lượt theo thứ tự thêm vào**. Nhờ vậy ngữ cảnh được cập nhật theo đúng thứ tự tập.
- **Dừng**: dừng bước đang xử lý của video hiện tại và giữ các video còn lại trong hàng đợi.
- **Tiếp tục**: tiếp tục từ bước đã dừng, giữ các bước và câu dịch/lồng tiếng đã hoàn thành, rồi xử lý lần lượt các video còn lại.
  Nếu dừng trong lúc nhận dạng hoặc xuất video, bước đó được chạy lại; các bước trước vẫn được giữ.
- Chọn một dòng để xem log chi tiết. Chuột phải để *Dừng*, *Tiếp tục*, *Huỷ* việc đang chờ, *Chạy lại* hoặc *Chép log* (gửi kèm khi báo lỗi).
- Tích ô **Chọn** để chọn nhiều video, hoặc dùng **Chọn tất cả** (`Ctrl+A`) / **Bỏ chọn**. Có thể chọn nhiều dòng bằng `Ctrl`/`Shift`.
- **Xoá đã chọn** (phím `Delete` hoặc menu chuột phải) gỡ video khỏi hàng đợi, giữ nguyên file và dữ liệu project.
  Nếu có video đang chạy trong phần đã chọn, bấm **Dừng** và đợi dừng hẳn trước khi xoá.
- **Xoá việc đã xong** dọn các việc đã kết thúc; giữ các video đang chờ hoặc đã dừng để tiếp tục.
- Video đang được xử lý bị **khoá chỉnh sửa** trong Editor (có dải thông báo màu cam); dữ liệu tự cập nhật khi xong.
- Thanh trạng thái dưới cùng cửa sổ luôn hiện tiến độ của việc đang chạy.

## 10. Mẫu phụ đề trong Editor

Vào **Editor → Phụ đề** để chỉnh font, viền, bóng, hộp nền, vị trí và lề, đồng thời xem trước ngay trên video.
Chọn mẫu rồi bấm **Áp**, hoặc bấm **Lưu preset** để lưu kiểu hiện tại. Lưu cùng tên để cập nhật mẫu,
lưu bằng tên khác để tạo mẫu mới. Các mẫu đã lưu và mẫu có sẵn (Review cổ điển, Vàng viền đen,
Hộp nền mờ, Short/TikTok) được dùng trực tiếp tại đây và trong cài đặt chạy hàng loạt.

## 11. Tài nguyên

![Tài nguyên](images/17-resources.png)

- **Công cụ**: FFmpeg (bắt buộc), libmpv (player mượt hơn, tua chính xác). Bấm
  **Tải / cập nhật** để tải bản mới. Sau khi tải libmpv, khởi động lại app.
- **Paraformer**: chọn CPU/CUDA/Tự động, bấm **Cài bộ nhận dạng + tải model**.
  Nhận dạng tiếng Trung/Anh; ngôn ngữ khác dùng SRT có sẵn.
- **Lưu trữ**: xem dung lượng cache của project, **dọn cache** (giữ lại file lồng tiếng từng câu), mở thư mục dữ liệu
  và **thư mục font**. Font chép vào thư mục font dùng được cho cả khung phát lẫn video xuất (khởi động lại app để khung phát nhận font mới).

## 12. Công cụ: ghép video

![Công cụ](images/18-tools.png)

Ghép nhiều video thành một, ví dụ ghép các tập đã xuất. Thêm file (hoặc kéo thả, hoặc *Thêm video đã xuất của project*),
sắp xếp thứ tự, chọn file đầu ra rồi bấm **Ghép**.

- Mặc định, công cụ chọn cấu hình hình ảnh phổ biến nhất. Nếu số tập bằng nhau, công cụ ưu tiên
  cấu hình xuất hiện trước. Các tập tương thích giữ nguyên hình. Công cụ kiểm tra âm thanh riêng,
  chỉ chuyển đổi khi cần và thêm khoảng lặng cho tập thiếu tiếng nếu các tập khác có tiếng.
- Khi cần chuyển sang H.264 hoặc H.265 8-bit 4:2:0, công cụ giữ tỷ lệ hình, phóng vừa khung chuẩn
  và thêm viền nếu khác tỷ lệ. Bitrate dựa trên từng tập gốc. Nếu tập chuyển đổi lớn hơn bản gốc
  trên 10%, công cụ thử giảm bitrate một lần nếu có thể. Đây là mục tiêu ước tính.
- Nhật ký cho biết tập nào được xử lý và dung lượng sau ghép so với tổng các tập gốc.
  Nếu cần dùng cài đặt xuất riêng cho cả phim hoặc gặp định dạng không hỗ trợ ghép tự động,
  chọn **Mã hoá lại toàn bộ**. Bật layer cũng tự động mã hoá lại toàn bộ phim.

## 13. Cài đặt chung

![Cài đặt](images/19-settings.png)

- Thư mục chứa project, ngôn ngữ mặc định.
- **Player**: tự động (libmpv nếu có), libmpv hoặc Qt. Đổi xong cần khởi động lại.
- **Paraformer chạy trên** (Tự động / CUDA / Chỉ CPU), số luồng CPU nhận dạng
  (*Tự động* = theo số nhân CPU), **số câu mỗi lần dịch** (giảm nếu LLM hay trả thiếu dòng), số luồng TTS song song.
- **Xuất video**:
  - Codec: mặc định **Tự động H.264**, ưu tiên GPU rời để mã hoá, sau đó thử GPU tích hợp hoặc CPU (x264). Có thể chọn cụ thể:
    NVIDIA NVENC, AMD AMF, Intel Quick Sync, Windows Media Foundation (mọi GPU), hoặc x264/x265 bằng CPU.
  - Chọn **Gần dung lượng gốc** để đặt lại các tùy chọn xuất về H.265 tự động, MP4, mục tiêu 100% từng tập,
    AAC stereo 128 kbps, giữ độ phân giải và FPS, nén lại một lần nếu vượt mục tiêu hơn 10%.
  - **Theo chất lượng** dùng CRF/CQ. Giá trị thấp hơn thường cho chất lượng cao hơn. Dung lượng thay đổi theo cảnh.
  - **Theo dung lượng gốc** tính riêng theo từng tập. Chọn 85% để nhắm khoảng 17 MB cho tập 20 MB.
    **Theo dung lượng mục tiêu** dùng cùng số MB cho mỗi tập. Đoạn xuất thử chỉ dùng phần tương ứng với thời lượng đoạn.
    Ứng dụng trừ bitrate âm thanh và dự trù 1% cho đóng gói. Thời lượng tính cả phần hình cuối được kéo dài cho lời thoại.
  - **VBR** cho phép đặt bitrate trung bình và đỉnh. **CBR** nhắm bitrate cố định. Đơn vị là kbps.
    Ở hai chế độ theo dung lượng, mức tối thiểu là sàn cho bitrate trung bình. Mức tối đa giới hạn đỉnh.
    Chọn 0 để trở về tự động. Nếu sàn cao, tệp có thể lớn hơn mục tiêu.
  - **Mã hóa 2 lượt** chạy hai lượt toàn video với x264/x265. NVENC dùng multipass theo khung hình.
    Các bộ mã hóa khác dùng một lượt. Tùy chọn này áp dụng cho VBR và hai chế độ theo dung lượng.
  - **Nén lại một lần nếu vượt ngưỡng** tính lại bitrate và xuất từ nguồn. Ứng dụng giữ bản nhỏ hơn.
    Ví dụ, mục tiêu 20 MB với ngưỡng 10% sẽ thử lại khi vượt 22 MB nếu vẫn có thể giảm bitrate.
    Dung lượng là ước tính. Hãy xem cảnh báo bitrate thấp ở cửa sổ xác nhận và thử một tập trước khi chạy nhiều tập.
  - Chọn khung 480p–2160p hoặc nhập kích thước riêng. Các mức có sẵn tự đổi chiều cho video dọc.
    Khi giữ tỷ lệ, video nằm vừa trong khung đã chọn. Kích thước xuất được làm tròn về số chẵn.
    Chọn **Tối đa 30** để giảm FPS của nguồn trên 30 fps và giữ nguyên các nguồn chậm hơn.
  - Âm thanh hỗ trợ AAC hoặc MP3, mono hoặc stereo, 32/44,1/48 kHz. Tốc độ mã hóa hình được quy đổi theo bộ mã hóa.
    Trong **Công cụ**, khi mã hoá lại toàn bộ, mục tiêu MB áp dụng cho toàn phim ghép,
    tỷ lệ phần trăm tính trên tổng các tệp nguồn và định dạng theo đuôi tệp đầu ra.
  - CPU mặc định giải mã nguồn, xử lý lớp hình, chèn phụ đề và trộn âm. Tuỳ chọn *Thử dùng GPU để giải mã video nguồn* có thể bật cho nguồn tương thích. Với MP4 ByteVC2 được hỗ trợ, app chuẩn hoá bản tạm sang VVC và giải mã bằng CPU.
- **Tăng tốc phần cứng**: danh sách GPU, các bộ mã hoá GPU **đã chạy thử thành công** trên máy, bộ mã hoá sẽ dùng
  khi xuất. Bấm **Dò lại phần cứng** sau khi đổi card hoặc cập nhật driver.

> Ví dụ trên laptop Radeon RX 5300M: xuất 60 giây video 1080p có vùng che mờ mất 13 giây bằng AMF, còn x264 (CPU) mất 27 giây.
> Nếu GPU lỗi giữa chừng khi xuất, app tự thử lại, rồi chuyển sang bộ mã hoá GPU khác hoặc CPU, không cần làm gì thêm.
> Nếu driver NVIDIA chưa hỗ trợ phiên bản NVENC của FFmpeg đi kèm, app có thể dùng bản FFmpeg trong PATH sau khi chạy thử NVENC thành công.

## 14. Phím tắt

| Phím | Tác dụng |
|---|---|
| Space | Phát / dừng |
| Ctrl + ← / → | Câu trước / câu sau |
| Alt + ← / → | Lùi / tới 3 giây |
| Ctrl + S | Lưu ngay (app vẫn tự lưu sau mỗi lần sửa) |
| Nhấp đúp vào ô trong bảng câu | Sửa trực tiếp |
| Delete (trong bảng câu) | Xoá các câu đang chọn |
| Ctrl + lăn chuột trên timeline | Phóng to / thu nhỏ |

## 15. Câu hỏi thường gặp và xử lý lỗi

**Đổi provider mặc định nhưng project vẫn dùng provider cũ?**
Project hoặc video đang chọn riêng một provider. Xem dòng **Đang dùng: … (từ video/project/mặc định)** ở tab
Provider (Editor) hoặc Cấu hình project, rồi chọn “Theo project (…)” / “Mặc định (…)” để kế thừa.

**Lỗi TTS `unknown voice 'alloy'`?**
Server TTS không có giọng đó. Vào Providers → profile TTS → **Chọn giọng…** để chọn một giọng mà server hỗ trợ.

**Dịch bị thiếu hoặc lệch dòng?**
App tự thử lại và chia nhỏ batch. Nếu vẫn lỗi, giảm *Số câu mỗi lần dịch* trong Cài đặt, hoặc đổi sang model tốt hơn.

**Chỉnh âm lượng gốc nhưng nghe vẫn như cũ?**
Kiểm tra chế độ đang là *Nghe: bản trộn*, và đợi dòng “đang trộn lại bản nghe thử…” dưới player biến mất.

**Khung phát đen hoặc giật?**
Vào Tài nguyên tải libmpv rồi khởi động lại. Nếu vẫn lỗi, chọn Player = Qt Multimedia trong Cài đặt.

**Không nhận dạng được (Paraformer lỗi)?**
Kiểm tra bộ nhận dạng Paraformer và ba model ở trang Tài nguyên, và chọn đúng ngôn ngữ gốc. Video không có tiếng nói rõ
(chỉ có nhạc) thì Paraformer có thể trả về rất ít câu.

**Xuất video không dùng GPU / log ghi “… chạy thử lỗi”?**
Vào Cài đặt → Tăng tốc phần cứng xem bộ mã hoá nào dùng được, bấm *Dò lại phần cứng* sau khi cập nhật driver card màn hình.
Laptop hai GPU AMD với driver cũ đôi khi từ chối mở AMF; khi đó app dùng Media Foundation hoặc CPU thay thế.

**Nhận dạng vẫn chạy bằng CPU?**
Log của job ghi thiết bị `cuda:0` hoặc `cpu`. Để dùng GPU NVIDIA, cài bản CUDA trong
Tài nguyên và chọn CUDA hoặc Tự động. Kiểm tra driver nếu CUDA không khả dụng.

**Phụ đề trong video xuất dùng sai font?**
Font cần được cài vào Windows, hoặc chép vào *thư mục font* (Tài nguyên → Thư mục font).

**Báo lỗi cho nhà phát triển**
Vào Hàng đợi, chuột phải job bị lỗi → **Chép log**, rồi gửi kèm mô tả lỗi.
