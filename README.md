# ✦ Karen LLM

**Phiên bản 1.1.0**

Ứng dụng Python (CustomTkinter) để chat với model LLM chạy **hoàn toàn trên máy cá nhân** (file GGUF, engine llama.cpp).

## Chạy
**Cách nhanh nhất:** tải `KLLM.exe` ở mục [Releases](https://github.com/HeriSoft/karen-llm/releases),
để vào một thư mục trống rồi chạy — không cần cài Python. App tự tạo `Models/`, `engine/`,
`config.json` ngay cạnh file exe. Toàn bộ mã nguồn đã được biên dịch thành mã máy trong exe (chống dịch ngược).

**Chạy từ mã nguồn:** nhấp đúp `run.bat` (lần đầu sẽ tự tạo `.venv` và cài thư viện), hoặc:

```powershell
.venv\Scripts\python.exe app.py
```

## Tính năng
- **Chọn model** trong thư mục `Models/` (tự quét mọi file `.gguf`, kể cả thư mục con).
- **Tải model mặc định** `Abiray/Inkling-2-Mini-Unbound-Uncensored-v3.1-GSQ-RCO-GGUF`: chọn bản quant (tự gợi ý bản vừa VRAM), kèm `mmproj` để đọc ảnh. Có % / tốc độ / thời gian còn lại, tạm dừng và tải tiếp được.
- **Engine llama.cpp** tự tải bản build chính thức mới nhất (CUDA 12.4 / CUDA 13.5 / Vulkan / CPU).
- **Tiến trình nạp model (%)** theo từng giai đoạn: đọc model → nạp tensor → KV cache → mmproj → warm-up.
- **Theo dõi tài nguyên trực tiếp**: CPU, RAM, GPU (% tải, nhiệt độ), VRAM và **RAM + VRAM model đang chiếm**.
- **Đính kèm**: 🖼 ảnh (cần mmproj), 📎 mọi loại file: txt/md/code, PDF, DOCX, XLSX, PPTX, CSV… Hỗ trợ kéo thả và Ctrl+V dán ảnh.
- Phản hồi dạng stream, hiển thị quá trình suy nghĩ (thu gọn được), tốc độ token/s, nút dừng, sao chép, định dạng code.

## Cấu trúc
```
app.py               giao diện
karen/engine.py      cài + chạy llama-server, stream chat (API OpenAI)
karen/monitor.py     CPU / RAM / GPU / VRAM (psutil + NVML)
karen/downloader.py  tải file có resume, liệt kê file Hugging Face
karen/attachments.py đọc ảnh / tài liệu
karen/updater.py     tự cập nhật từ GitHub Releases
karen/version.py     số phiên bản
Models/              đặt model .gguf ở đây
engine/              llama.cpp được tải về
```

## Cập nhật tự động
Khi mở app, Karen LLM hỏi GitHub Releases của repo này xem có bản mới hơn không (tắt được ở ô
“Tự kiểm tra cập nhật khi mở” cuối thanh bên, hoặc bấm “Kiểm tra cập nhật” bất cứ lúc nào).
Nếu có, app hỏi bạn trước rồi tự cập nhật:
- **Bản `.exe`:** tải `KLLM.exe` mới, đợi app đóng, thay file rồi mở lại.
- **Chạy từ mã nguồn:** tải mã nguồn bản mới, chép đè, cài thư viện mới nếu cần rồi khởi động lại.

`Models/`, `engine/`, `config.json`, `.venv/` và `logs/` luôn được giữ nguyên.

## Đóng gói KLLM.exe
Cần Visual Studio Build Tools (workload C++). Cài Nuitka rồi build:

```powershell
.venv\Scripts\python.exe -m pip install nuitka
.venv\Scripts\python.exe build.py
```

Kết quả: `build/KLLM.exe` (một file duy nhất, chạy không cần Python).

## Phát hành bản mới
1. Tăng `__version__` trong `karen/version.py`.
2. Commit, push, build `KLLM.exe`, rồi tạo release có tag trùng số phiên bản kèm file exe:

```powershell
gh release create v1.1.0 --title "Karen LLM 1.1.0" --notes "Những thay đổi…" build/KLLM.exe
```
