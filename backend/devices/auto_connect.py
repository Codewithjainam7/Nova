import socket
import threading
from zeroconf import ServiceBrowser, ServiceListener, Zeroconf
from backend.core.logger import app_logger
from backend.devices.core import DeviceManager


class ADBListener(ServiceListener):
    def __init__(self, device_manager: DeviceManager):
        self.device_manager = device_manager
        self._lock = threading.Lock()

    def remove_service(self, zeroconf, type, name):
        app_logger.debug(f"[Auto-ADB] Wireless ADB service removed: {name}")

    def update_service(self, zeroconf, type, name):
        self._handle_service(zeroconf, type, name)

    def add_service(self, zeroconf, type, name):
        self._handle_service(zeroconf, type, name)

    def _handle_service(self, zeroconf, type, name):
        try:
            info = zeroconf.get_service_info(type, name)
            if not info or not info.addresses or not info.port:
                return

            ipv4_addrs = []
            for raw_addr in info.addresses:
                if len(raw_addr) == 4:
                    ip = socket.inet_ntoa(raw_addr)
                    if DeviceManager._is_private_host_ip(ip):
                        ipv4_addrs.append(ip)

            if not ipv4_addrs:
                return

            ip_port = f"{ipv4_addrs[0]}:{info.port}"
            with self._lock:
                active = self.device_manager.get_connected_devices(auto_discover=False)
                if ip_port in active:
                    return

                if not DeviceManager._probe_tcp_port(ipv4_addrs[0], info.port, timeout=0.6):
                    return

                app_logger.info(f"[Auto-ADB] Found wireless ADB service at {ip_port}")
                if self.device_manager.connect(ip_port):
                    app_logger.info(f"[Auto-ADB] Successfully connected automatically via mDNS: {ip_port}")
        except Exception as e:
            app_logger.debug(f"[Auto-ADB] mDNS handler notice: {e}")


def start_auto_adb(device_manager: DeviceManager):
    """Starts a background zeroconf browser to auto-discover wireless ADB."""
    zeroconf = Zeroconf()
    listener = ADBListener(device_manager)
    # The standard mDNS service type for Android 11+ wireless debugging
    browser = ServiceBrowser(zeroconf, "_adb-tls-connect._tcp.local.", listener)

    app_logger.info("[Auto-ADB] Started listening for Android Wireless Debugging on the local network...")
    return zeroconf, browser
