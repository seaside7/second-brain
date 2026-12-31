"""AI Content Studio - encrypted storage for analytics OAuth tokens (Fernet / AES-128-CBC + HMAC).

- The key lives in a separate file (ANALYTICS_KEY_FILE, mode 600). On the VPS it is generated there and never
  leaves the server. Tokens are stored as <name>.enc; a plaintext copy is removed once it is encrypted.
- Secrets are never printed or logged. Errors carry only file names.
- Only the read-only analytics tokens use this store. Publishing tokens stay on the Windows PC, untouched.
"""
from __future__ import annotations

import os
from pathlib import Path

import config


def key_path() -> Path:
    return Path(config.get('ANALYTICS_KEY_FILE') or
                config.REPO / '.agent' / 'workspaces' / 'personal' / 'analytics.key')


def _fernet():
    from cryptography.fernet import Fernet
    p = key_path()
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)   # never overwrite an existing key
        with os.fdopen(fd, 'wb') as f:
            f.write(Fernet.generate_key())
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return Fernet(p.read_bytes().strip())


def write_secret(path: Path, text: str) -> Path:
    """Encrypt text to <path>.enc (atomic write) and remove any plaintext copy. Returns the encrypted file."""
    enc = path.with_name(path.name + '.enc')
    tmp = enc.with_name(enc.name + '.tmp')
    tmp.write_bytes(_fernet().encrypt(text.encode('utf-8')))
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, enc)
    path.unlink(missing_ok=True)
    return enc


def read_secret(path: Path) -> str:
    """Decrypted text from <path>.enc, or the plaintext file if no encrypted copy exists yet (migration)."""
    enc = path.with_name(path.name + '.enc')
    if enc.exists():
        return _fernet().decrypt(enc.read_bytes()).decode('utf-8')
    if path.exists():
        return path.read_text(encoding='utf-8')
    raise FileNotFoundError(path.name)


def exists(path: Path) -> bool:
    return path.with_name(path.name + '.enc').exists() or path.exists()
