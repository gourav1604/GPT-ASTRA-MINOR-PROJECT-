from __future__ import annotations

import ipaddress
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, List, Optional, Tuple

import uvicorn

logger = logging.getLogger(__name__)


def get_lan_ipv4_addresses() -> List[str]:
    """Return non-loopback local IPv4 addresses sorted with private LAN IPs first."""
    ips: List[str] = []

    def _add(ip_str: str) -> None:
        if not ip_str or ip_str.startswith("127.") or ip_str.startswith("169.254."):
            return
        try:
            addr = ipaddress.IPv4Address(ip_str)
        except ipaddress.AddressValueError:
            return
        if addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast:
            return
        if ip_str not in ips:
            ips.append(ip_str)

    # Probe outbound default route interface without sending packets.
    for target in (("8.8.8.8", 80), ("192.168.1.1", 80), ("10.0.0.1", 80)):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(target)
            _add(sock.getsockname()[0])
        except OSError:
            pass
        finally:
            sock.close()

    try:
        hostname = socket.gethostname()
        _, _, addr_list = socket.gethostbyname_ex(hostname)
        for ip_str in addr_list:
            _add(ip_str)
    except OSError:
        pass

    try:
        for info in socket.getaddrinfo(None, 0, socket.AF_INET):
            _add(info[4][0])
    except OSError:
        pass

    # Prefer RFC1918 LAN addresses (192.168.x.x, 10.x.x.x, 172.16-31.x.x) first.
    def _sort_key(ip_str: str) -> Tuple[int, str]:
        if ip_str.startswith("192.168."):
            return (0, ip_str)
        if ip_str.startswith("10."):
            return (1, ip_str)
        if ip_str.startswith("172."):
            return (2, ip_str)
        return (3, ip_str)

    return sorted(ips, key=_sort_key)


def _find_openssl_bin() -> Optional[str]:
    """Locate openssl executable on PATH or common Git for Windows install directories."""
    on_path = shutil.which("openssl")
    if on_path:
        return on_path

    candidates = [
        Path(r"C:\Program Files\Git\mingw64\bin\openssl.exe"),
        Path(r"C:\Program Files\Git\usr\bin\openssl.exe"),
        Path(r"C:\Program Files (x86)\Git\mingw64\bin\openssl.exe"),
        Path(r"C:\Program Files\OpenSSL-Win64\bin\openssl.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _build_san_entries(lan_ips: List[str]) -> List[str]:
    dns_names = ["localhost"]
    ip_entries = ["127.0.0.1"]
    for ip_str in lan_ips:
        if ip_str not in ip_entries:
            ip_entries.append(ip_str)
    entries = [f"DNS:{name}" for name in dns_names]
    entries.extend(f"IP:{ip_str}" for ip_str in ip_entries)
    return entries


def ensure_local_https_cert(
    certs_dir: Path,
    lan_ips: Optional[List[str]] = None,
) -> Optional[Tuple[Path, Path]]:
    """Create or reuse a self-signed local HTTPS certificate matching current LAN IPs."""
    certs_dir.mkdir(parents=True, exist_ok=True)
    cert_path = certs_dir / "phone_cert.pem"
    key_path = certs_dir / "phone_key.pem"
    meta_path = certs_dir / "phone_san.txt"
    conf_path = certs_dir / "openssl.cnf"

    resolved_ips = lan_ips if lan_ips is not None else get_lan_ipv4_addresses()
    san_entries = _build_san_entries(resolved_ips)
    san_line = ", ".join(san_entries)

    if cert_path.is_file() and key_path.is_file() and meta_path.is_file():
        try:
            existing_san = meta_path.read_text(encoding="utf-8").strip()
            if existing_san == san_line:
                return cert_path, key_path
        except OSError:
            pass

    openssl_bin = _find_openssl_bin()
    if not openssl_bin:
        logger.warning("OpenSSL executable not found; HTTPS phone companion server disabled.")
        if cert_path.is_file() and key_path.is_file():
            return cert_path, key_path
        return None

    alt_names_lines = []
    dns_idx = 1
    ip_idx = 1
    for entry in san_entries:
        if entry.startswith("DNS:"):
            alt_names_lines.append(f"DNS.{dns_idx} = {entry[4:]}")
            dns_idx += 1
        elif entry.startswith("IP:"):
            alt_names_lines.append(f"IP.{ip_idx} = {entry[3:]}")
            ip_idx += 1

    conf_content = "\n".join(
        [
            "[req]",
            "default_bits = 2048",
            "prompt = no",
            "default_md = sha256",
            "x509_extensions = v3_req",
            "distinguished_name = dn",
            "",
            "[dn]",
            "CN = BusEntryExitPhoneLocal",
            "",
            "[v3_req]",
            "subjectAltName = @alt_names",
            "",
            "[alt_names]",
            *alt_names_lines,
            "",
        ]
    )
    conf_path.write_text(conf_content, encoding="utf-8")

    cmd = [
        openssl_bin,
        "req",
        "-x509",
        "-nodes",
        "-days",
        "825",
        "-newkey",
        "rsa:2048",
        "-keyout",
        str(key_path),
        "-out",
        str(cert_path),
        "-config",
        str(conf_path),
        "-extensions",
        "v3_req",
    ]
    env = os.environ.copy()
    env.setdefault("MSYS_NO_PATHCONV", "1")
    env.setdefault("MSYS2_ARG_CONV_EXCL", "*")

    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Failed to invoke OpenSSL for phone HTTPS certificate: %s", exc)
        return None

    if completed.returncode != 0 or not cert_path.is_file() or not key_path.is_file():
        logger.warning(
            "OpenSSL cert generation failed (rc=%s): %s",
            completed.returncode,
            (completed.stderr or completed.stdout or "").strip(),
        )
        return None

    meta_path.write_text(san_line, encoding="utf-8")
    return cert_path, key_path


class PhoneHttpsServer:
    """Thread-safe companion HTTPS uvicorn server so phone browsers allow getUserMedia."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._server: Optional[uvicorn.Server] = None
        self._thread: Optional[threading.Thread] = None
        self._port: int = 8443
        self._running: bool = False
        self._last_error: Optional[str] = None

    def start(self, app: Any, certs_dir: Path, port: int = 8443) -> bool:
        with self._lock:
            if self._running:
                return True
            self._port = int(port)
            self._last_error = None
            pair = ensure_local_https_cert(certs_dir)
            if pair is None:
                self._last_error = "OpenSSL certificate unavailable for HTTPS phone server."
                return False
            cert_path, key_path = pair

            config = uvicorn.Config(
                app=app,
                host="0.0.0.0",
                port=self._port,
                ssl_certfile=str(cert_path),
                ssl_keyfile=str(key_path),
                lifespan="off",
                log_config=None,
                access_log=False,
            )
            server = uvicorn.Server(config)
            # Main uvicorn process handles Ctrl+C/signals; avoid signal errors on worker thread.
            server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

            thread = threading.Thread(
                target=self._run_server,
                args=(server,),
                daemon=True,
                name="phone-https-server",
            )
            self._server = server
            self._thread = thread
            self._running = True
            thread.start()

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and thread.is_alive():
                if server.started:
                    return True
                time.sleep(0.05)
            return thread.is_alive()

    def _run_server(self, server: uvicorn.Server) -> None:
        try:
            server.run()
        except OSError as exc:
            logger.warning("Phone HTTPS server failed to bind port %s: %s", self._port, exc)
            with self._lock:
                self._last_error = str(exc)
        except Exception as exc:  # pragma: no cover - defensive runtime log
            logger.warning("Phone HTTPS server stopped with error: %s", exc)
            with self._lock:
                self._last_error = str(exc)
        finally:
            with self._lock:
                self._running = False
                self._server = None

    def stop(self) -> None:
        with self._lock:
            server = self._server
            thread = self._thread
        if server is not None:
            server.should_exit = True
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        with self._lock:
            self._running = False
            self._server = None
            self._thread = None

    def is_running(self) -> bool:
        with self._lock:
            return self._running and self._thread is not None and self._thread.is_alive()

    def last_error(self) -> Optional[str]:
        with self._lock:
            return self._last_error


phone_https_server = PhoneHttpsServer()
