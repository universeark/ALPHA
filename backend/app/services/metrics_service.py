"""ALPHA System Metrics Service"""
import asyncio
import platform
import socket
from datetime import datetime
from typing import Dict, Any, Optional, List
from dataclasses import dataclass, asdict

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    psutil = None
    HAS_PSUTIL = False

try:
    import GPUtil
    HAS_GPUTIL = True
except ImportError:
    GPUtil = None
    HAS_GPUTIL = False

from app.core.config import settings
from app.core.logging import get_logger
from app.core.websocket_manager import broadcast_metrics

logger = get_logger(__name__)


@dataclass
class SystemMetrics:
    """System metrics snapshot."""
    timestamp: str
    
    # CPU
    cpu_percent: float
    cpu_per_core: List[float]
    cpu_freq_current: Optional[float] = None
    cpu_freq_min: Optional[float] = None
    cpu_freq_max: Optional[float] = None
    cpu_count_logical: int = 0
    cpu_count_physical: int = 0
    load_avg_1m: float = 0.0
    load_avg_5m: float = 0.0
    load_avg_15m: float = 0.0
    
    # Memory
    memory_total: int = 0
    memory_available: int = 0
    memory_used: int = 0
    memory_percent: float = 0.0
    swap_total: int = 0
    swap_used: int = 0
    swap_percent: float = 0.0
    
    # Disk
    disk_total: int = 0
    disk_used: int = 0
    disk_free: int = 0
    disk_percent: float = 0.0
    disk_read_bytes: int = 0
    disk_write_bytes: int = 0
    disk_read_count: int = 0
    disk_write_count: int = 0
    
    # Network
    net_bytes_sent: int = 0
    net_bytes_recv: int = 0
    net_packets_sent: int = 0
    net_packets_recv: int = 0
    net_errin: int = 0
    net_errout: int = 0
    net_dropin: int = 0
    net_dropout: int = 0
    
    # GPU
    gpu_count: int = 0
    gpus: List[Dict[str, Any]] = None
    
    # Process
    process_count: int = 0
    thread_count: int = 0
    
    # System
    boot_time: str = ""
    uptime_seconds: float = 0.0
    platform: str = ""
    hostname: str = ""
    python_version: str = ""
    
    def __post_init__(self):
        if self.gpus is None:
            self.gpus = []


class MetricsService:
    """System metrics collection and broadcasting."""
    
    def __init__(self):
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._interval = settings.metrics.interval_seconds
        self._broadcast_ws = settings.metrics.broadcast_ws
        self._gpu_monitoring = settings.metrics.gpu_monitoring
        self._last_disk_io = None
        self._last_net_io = None
        self._last_time = None
    
    async def initialize(self) -> None:
        """Initialize metrics service."""
        if psutil:
            self._last_disk_io = psutil.disk_io_counters()
            self._last_net_io = psutil.net_io_counters()
        self._last_time = datetime.now()
        logger.info("metrics_service_initialized", interval=self._interval)
    
    async def start(self) -> None:
        """Start metrics collection loop."""
        if self._running:
            return
        
        self._running = True
        self._task = asyncio.create_task(self._collection_loop())
        logger.info("metrics_collection_started")
    
    async def stop(self) -> None:
        """Stop metrics collection."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("metrics_collection_stopped")
    
    async def _collection_loop(self) -> None:
        """Main metrics collection loop."""
        while self._running:
            try:
                metrics = await self.collect()
                
                if self._broadcast_ws:
                    await broadcast_metrics(asdict(metrics))
                
            except Exception as e:
                logger.error("metrics_collection_error", error=str(e))
            
            await asyncio.sleep(self._interval)
    
    async def collect(self) -> SystemMetrics:
        """Collect single metrics snapshot in a worker thread without blocking asyncio."""
        return await asyncio.get_event_loop().run_in_executor(None, self._collect_sync)

    def _collect_sync(self) -> SystemMetrics:
        """Synchronous hardware telemetry collection."""
        now = datetime.now()
        dt = (now - self._last_time).total_seconds() if self._last_time else 1.0
        self._last_time = now
        
        # CPU
        cpu_percent = psutil.cpu_percent(interval=None)
        cpu_per_core = psutil.cpu_percent(interval=None, percpu=True)
        cpu_freq = psutil.cpu_freq()
        cpu_count_logical = psutil.cpu_count(logical=True)
        cpu_count_physical = psutil.cpu_count(logical=False)
        
        try:
            load_avg = psutil.getloadavg()
            load_1m, load_5m, load_15m = load_avg
        except AttributeError:
            load_1m = load_5m = load_15m = 0.0
        
        # Memory
        memory = psutil.virtual_memory()
        swap = psutil.swap_memory()
        
        # Disk
        disk = psutil.disk_usage("/")
        disk_io = psutil.disk_io_counters()
        
        # Network
        net_io = psutil.net_io_counters()
        
        # GPU
        gpus = []
        gpu_count = 0
        if self._gpu_monitoring:
            try:
                gpu_list = GPUtil.getGPUs()
                gpu_count = len(gpu_list)
                for gpu in gpu_list:
                    gpus.append({
                        "id": gpu.id,
                        "name": gpu.name,
                        "load": gpu.load * 100,
                        "memory_total": gpu.memoryTotal,
                        "memory_used": gpu.memoryUsed,
                        "memory_free": gpu.memoryFree,
                        "memory_percent": (gpu.memoryUsed / gpu.memoryTotal * 100) if gpu.memoryTotal else 0,
                        "temperature": gpu.temperature,
                        "uuid": gpu.uuid,
                    })
            except Exception as e:
                logger.debug("gpu_metrics_failed", error=str(e))
        
        # Process counts
        process_count = len(psutil.pids())
        thread_count = sum(p.num_threads() for p in psutil.process_iter(['num_threads']) if p.info['num_threads'])
        
        # System info
        boot_time = datetime.fromtimestamp(psutil.boot_time())
        uptime = (now - boot_time).total_seconds()
        
        # Calculate rates
        disk_read_rate = 0
        disk_write_rate = 0
        disk_read_count_rate = 0
        disk_write_count_rate = 0
        net_sent_rate = 0
        net_recv_rate = 0
        
        if self._last_disk_io and disk_io and dt > 0:
            disk_read_rate = (disk_io.read_bytes - self._last_disk_io.read_bytes) / dt
            disk_write_rate = (disk_io.write_bytes - self._last_disk_io.write_bytes) / dt
            disk_read_count_rate = (disk_io.read_count - self._last_disk_io.read_count) / dt
            disk_write_count_rate = (disk_io.write_count - self._last_disk_io.write_count) / dt
        
        if self._last_net_io and net_io and dt > 0:
            net_sent_rate = (net_io.bytes_sent - self._last_net_io.bytes_sent) / dt
            net_recv_rate = (net_io.bytes_recv - self._last_net_io.bytes_recv) / dt
        
        self._last_disk_io = disk_io
        self._last_net_io = net_io
        
        return SystemMetrics(
            timestamp=now.isoformat(),
            
            # CPU
            cpu_percent=cpu_percent,
            cpu_per_core=cpu_per_core,
            cpu_freq_current=cpu_freq.current if cpu_freq else None,
            cpu_freq_min=cpu_freq.min if cpu_freq else None,
            cpu_freq_max=cpu_freq.max if cpu_freq else None,
            cpu_count_logical=cpu_count_logical,
            cpu_count_physical=cpu_count_physical,
            load_avg_1m=load_1m,
            load_avg_5m=load_5m,
            load_avg_15m=load_15m,
            
            # Memory
            memory_total=memory.total,
            memory_available=memory.available,
            memory_used=memory.used,
            memory_percent=memory.percent,
            swap_total=swap.total,
            swap_used=swap.used,
            swap_percent=swap.percent,
            
            # Disk
            disk_total=disk.total,
            disk_used=disk.used,
            disk_free=disk.free,
            disk_percent=disk.percent,
            disk_read_bytes=disk_io.read_bytes if disk_io else 0,
            disk_write_bytes=disk_io.write_bytes if disk_io else 0,
            disk_read_count=disk_io.read_count if disk_io else 0,
            disk_write_count=disk_io.write_count if disk_io else 0,
            
            # Network
            net_bytes_sent=net_io.bytes_sent if net_io else 0,
            net_bytes_recv=net_io.bytes_recv if net_io else 0,
            net_packets_sent=net_io.packets_sent if net_io else 0,
            net_packets_recv=net_io.packets_recv if net_io else 0,
            net_errin=net_io.errin if net_io else 0,
            net_errout=net_io.errout if net_io else 0,
            net_dropin=net_io.dropin if net_io else 0,
            net_dropout=net_io.dropout if net_io else 0,
            
            # GPU
            gpu_count=gpu_count,
            gpus=gpus,
            
            # Process
            process_count=process_count,
            thread_count=thread_count,
            
            # System
            boot_time=boot_time.isoformat(),
            uptime_seconds=uptime,
            platform=platform.platform(),
            hostname=socket.gethostname(),
            python_version=platform.python_version(),
        )
    
    async def get_current(self) -> SystemMetrics:
        """Get current metrics snapshot."""
        return await self.collect()
    
    def get_summary(self) -> Dict[str, Any]:
        """Get metrics summary for health check."""
        # This would be called from a synchronous context
        cpu = psutil.cpu_percent(interval=0.1)
        memory = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        
        return {
            "cpu_percent": cpu,
            "memory_percent": memory.percent,
            "disk_percent": disk.percent,
            "healthy": cpu < 90 and memory.percent < 90 and disk.percent < 90,
        }


# Global instance
metrics_service = MetricsService()