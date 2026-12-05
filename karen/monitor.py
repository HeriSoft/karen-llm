"""CPU / RAM / GPU / VRAM monitoring."""
import psutil

try:
    import pynvml  # provided by the nvidia-ml-py package
except Exception:  # pragma: no cover
    pynvml = None


class SystemMonitor:
    def __init__(self):
        self.gpu_ok = False
        self.gpu_name = "Không có GPU NVIDIA"
        self.handle = None
        self.cuda_driver = 0
        if pynvml is not None:
            try:
                pynvml.nvmlInit()
                self.handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                name = pynvml.nvmlDeviceGetName(self.handle)
                self.gpu_name = name.decode() if isinstance(name, bytes) else name
                try:
                    self.cuda_driver = pynvml.nvmlSystemGetCudaDriverVersion()
                except Exception:
                    self.cuda_driver = 0
                self.gpu_ok = True
            except Exception:
                self.gpu_ok = False
        psutil.cpu_percent(None)

    @property
    def vram_total(self) -> int:
        if not self.gpu_ok:
            return 0
        try:
            return pynvml.nvmlDeviceGetMemoryInfo(self.handle).total
        except Exception:
            return 0

    @staticmethod
    def process_rss(pid: int | None) -> int:
        """RAM physically used by the process (working set)."""
        if not pid:
            return 0
        try:
            return psutil.Process(pid).memory_info().rss
        except Exception:
            return 0

    @staticmethod
    def process_read(pid: int | None) -> int:
        """Bytes the process has read from disk (tracks model loading when mmap is off)."""
        if not pid:
            return 0
        try:
            return psutil.Process(pid).io_counters().read_bytes
        except Exception:
            return 0

    def process_vram(self, pid: int | None) -> int | None:
        """Per-process VRAM. Returns None when the driver does not expose it (common on Windows WDDM)."""
        if not (self.gpu_ok and pid):
            return None
        found = None
        for fn in ("nvmlDeviceGetComputeRunningProcesses", "nvmlDeviceGetGraphicsRunningProcesses"):
            try:
                for p in getattr(pynvml, fn)(self.handle):
                    if p.pid == pid and p.usedGpuMemory:
                        found = (found or 0) + p.usedGpuMemory
            except Exception:
                pass
        return found

    def snapshot(self, pid: int | None = None) -> dict:
        vm = psutil.virtual_memory()
        d = {
            "cpu": psutil.cpu_percent(None),
            "ram_used": vm.total - vm.available,
            "ram_total": vm.total,
            "ram_pct": vm.percent,
            "proc_rss": self.process_rss(pid),
            "proc_read": self.process_read(pid),
            "proc_vram": self.process_vram(pid),
            "gpu_ok": self.gpu_ok,
            "gpu_name": self.gpu_name,
        }
        if self.gpu_ok:
            try:
                mem = pynvml.nvmlDeviceGetMemoryInfo(self.handle)
                util = pynvml.nvmlDeviceGetUtilizationRates(self.handle)
                d.update(vram_used=mem.used, vram_total=mem.total, gpu_util=util.gpu)
                try:
                    d["gpu_temp"] = pynvml.nvmlDeviceGetTemperature(self.handle, pynvml.NVML_TEMPERATURE_GPU)
                except Exception:
                    d["gpu_temp"] = None
            except Exception:
                d["gpu_ok"] = False
        return d
