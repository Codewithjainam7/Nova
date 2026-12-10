import base64
import ctypes
import os
import sys
from pathlib import Path
from typing import Optional
from cryptography.fernet import Fernet
from backend.core.logger import app_logger


def _dpapi_protect(raw: bytes) -> Optional[bytes]:
    """Protects secret bytes using Windows DPAPI when available."""
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        buf = (ctypes.c_byte * len(raw))(*raw)
        in_blob = DATA_BLOB(len(raw), buf)
        out_blob = DATA_BLOB()
        if crypt32.CryptProtectData(ctypes.byref(in_blob), "ADA_MASTER_KEY", None, None, None, 0, ctypes.byref(out_blob)):
            try:
                return ctypes.string_at(out_blob.pbData, out_blob.cbData)
            finally:
                kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return None
    return None


def _dpapi_unprotect(enc: bytes) -> Optional[bytes]:
    if sys.platform != "win32":
        return None
    try:
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        buf = (ctypes.c_byte * len(enc))(*enc)
        in_blob = DATA_BLOB(len(enc), buf)
        out_blob = DATA_BLOB()
        if crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
            try:
                return ctypes.string_at(out_blob.pbData, out_blob.cbData)
            finally:
                kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return None
    return None


class CredentialsManager:
    """
    Manages secure symmetric encryption and decryption of API keys and OAuth tokens.
    Loads keys from NOVA_ENCRYPTION_KEY, OS keyring, or Windows DPAPI-protected local user storage.
    """
    def __init__(self, key: Optional[bytes] = None):
        self._key = self._resolve_or_create_key(key)
        self.cipher_suite = Fernet(self._key)

    @staticmethod
    def _resolve_or_create_key(explicit_key: Optional[bytes]) -> bytes:
        if explicit_key:
            return explicit_key

        env_key = os.environ.get("NOVA_ENCRYPTION_KEY", "").strip()
        if env_key:
            return env_key.encode()

        # Optional OS keyring support if installed
        try:
            import keyring
            kr_key = keyring.get_password("ADA_MARK_VII", "NOVA_ENCRYPTION_KEY")
            if kr_key:
                return kr_key.encode()
        except Exception:
            pass

        # Persistent Windows DPAPI or user-private local key (never hardcoded in repo)
        key_dir = Path.home() / ".ada"
        dpapi_path = key_dir / "master.dpapi"
        raw_path = key_dir / "master.key"
        try:
            key_dir.mkdir(parents=True, exist_ok=True)
            if dpapi_path.exists():
                unprotected = _dpapi_unprotect(dpapi_path.read_bytes())
                if unprotected:
                    return unprotected
            if raw_path.exists():
                raw_bytes = raw_path.read_bytes().strip()
                if len(raw_bytes) >= 32:
                    return raw_bytes

            generated = Fernet.generate_key()
            protected = _dpapi_protect(generated)
            if protected is not None:
                dpapi_path.write_bytes(protected)
            else:
                raw_path.write_bytes(generated)
                try:
                    os.chmod(raw_path, 0o600)
                except Exception:
                    pass
            return generated
        except Exception as e:
            app_logger.warning(f"CredentialsManager using ephemeral session key ({e}); set NOVA_ENCRYPTION_KEY for persistence.")
            return base64.urlsafe_b64encode(os.urandom(32))

    def encrypt(self, data: str) -> str:
        """Encrypts a plaintext string."""
        if not data:
            return data
        return self.cipher_suite.encrypt(data.encode()).decode()

    def decrypt(self, encrypted_data: str) -> str:
        """Decrypts a previously encrypted string."""
        if not encrypted_data:
            return encrypted_data
        try:
            return self.cipher_suite.decrypt(encrypted_data.encode()).decode()
        except Exception as e:
            app_logger.error(f"Failed to decrypt credentials: {e}")
            raise ValueError("Decryption failed. The encryption key may have changed.")
