# ✦ Karen LLM

**Phiên bản 1.0.0**

Ứng dụng Python (CustomTkinter) để chat với model LLM chạy **hoàn toàn trên máy cá nhân** (file GGUF, engine llama.cpp).

## Chạy
Nhấp đúp `run.bat` (lần đầu sẽ tự tạo `.venv` và cài thư viện), hoặc:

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
Nếu có, app hỏi bạn trước, tải mã nguồn của bản mới, chép đè các file của app rồi tự khởi động lại.
`Models/`, `engine/`, `config.json`, `.venv/` và `logs/` được giữ nguyên; file cũ được sao lưu vào `temp/backup_*`.
Nếu `requirements.txt` thay đổi, thư viện mới được cài tự động.

## Phát hành bản mới
1. Tăng `__version__` trong `karen/version.py` (ví dụ `1.1.0`).
2. Commit, push, rồi tạo release có tag trùng số phiên bản:

```powershell
gh release create v1.1.0 --title "Karen LLM 1.1.0" --notes "Những thay đổi…"
```
