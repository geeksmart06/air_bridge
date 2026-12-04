"""Cryptography Module for Air Bridge.

Provides RSA-2048 keypair generation, PEM serialization, node fingerprinting,
and hybrid AES-256-GCM + RSA-OAEP end-to-end encryption/decryption.
"""

import base64
import hashlib
import os
from pathlib import Path
from typing import Tuple, Dict, Any, Optional

from cryptography.hazmat.primitives.asymmetric import rsa, padding
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def generate_rsa_keypair(key_size: int = 2048) -> Tuple[rsa.RSAPrivateKey, rsa.RSAPublicKey]:
    """Generate a new RSA private/public keypair."""
    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=key_size,
    )
    return private_key, private_key.public_key()


def export_private_key_pem(private_key: rsa.RSAPrivateKey) -> str:
    """Serialize private key to PEM formatted string."""
    pem_bytes = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return pem_bytes.decode("utf-8")


def export_public_key_pem(public_key: rsa.RSAPublicKey) -> str:
    """Serialize public key to PEM formatted string."""
    pem_bytes = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return pem_bytes.decode("utf-8")


def load_private_key_pem(pem_str: str) -> rsa.RSAPrivateKey:
    """Load private key from PEM string."""
    key = serialization.load_pem_private_key(
        pem_str.encode("utf-8"),
        password=None,
    )
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("Loaded key is not an RSA private key.")
    return key


def load_public_key_pem(pem_str: str) -> rsa.RSAPublicKey:
    """Load public key from PEM string."""
    key = serialization.load_pem_public_key(
        pem_str.encode("utf-8"),
    )
    if not isinstance(key, rsa.RSAPublicKey):
        raise ValueError("Loaded key is not an RSA public key.")
    return key


def get_fingerprint(public_key_pem: str) -> str:
    """Calculate SHA-256 fingerprint for a public key PEM string.
    
    Returns a clean 16-character hex string prefix representing the unique Node ID.
    """
    clean_pem = public_key_pem.strip()
    digest = hashlib.sha256(clean_pem.encode("utf-8")).hexdigest()
    return f"node_{digest[:16]}"


def encrypt_hybrid(plaintext: str, recipient_public_key_pem: str) -> Dict[str, str]:
    """Encrypt a text message using AES-256-GCM and encrypt the AES key with RSA-OAEP.

    Returns a dictionary with base64-encoded components:
        - encrypted_aes_key: AES key encrypted with recipient's RSA public key.
        - nonce: 12-byte initialization vector.
        - ciphertext: AES-GCM encrypted payload (including tag).
    """
    recipient_pub_key = load_public_key_pem(recipient_public_key_pem)

    # 1. Generate ephemeral 256-bit AES key and 12-byte nonce
    aes_key = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)

    # 2. Encrypt plaintext using AES-256-GCM
    aesgcm = AESGCM(aes_key)
    plaintext_bytes = plaintext.encode("utf-8")
    ciphertext = aesgcm.encrypt(nonce, plaintext_bytes, associated_data=None)

    # 3. Encrypt AES key using recipient RSA public key (OAEP + SHA256)
    encrypted_aes_key = recipient_pub_key.encrypt(
        aes_key,
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )

    return {
        "encrypted_aes_key": base64.b64encode(encrypted_aes_key).decode("utf-8"),
        "nonce": base64.b64encode(nonce).decode("utf-8"),
        "ciphertext": base64.b64encode(ciphertext).decode("utf-8"),
    }


def decrypt_hybrid(encrypted_payload: Dict[str, str], private_key: rsa.RSAPrivateKey) -> str:
    """Decrypt a hybrid encrypted message using recipient's RSA private key.

    Requires encrypted_payload dictionary containing:
        - encrypted_aes_key (base64)
        - nonce (base64)
        - ciphertext (base64)
    """
    try:
        encrypted_aes_key = base64.b64decode(encrypted_payload["encrypted_aes_key"])
        nonce = base64.b64decode(encrypted_payload["nonce"])
        ciphertext = base64.b64decode(encrypted_payload["ciphertext"])
    except KeyError as e:
        raise ValueError(f"Missing required payload key for decryption: {e}")
    except Exception as e:
        raise ValueError(f"Invalid base64 encoding in encrypted payload: {e}")

    # 1. Decrypt AES key with RSA private key
    try:
        aes_key = private_key.decrypt(
            encrypted_aes_key,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=None,
            ),
        )
    except Exception as e:
        raise ValueError(f"Failed to decrypt AES key with RSA private key: {e}")

    # 2. Decrypt ciphertext with AES-256-GCM
    try:
        aesgcm = AESGCM(aes_key)
        plaintext_bytes = aesgcm.decrypt(nonce, ciphertext, associated_data=None)
        return plaintext_bytes.decode("utf-8")
    except Exception as e:
        raise ValueError(f"Failed to decrypt payload with AES-GCM (corrupted or tampered): {e}")


def get_or_create_keypair(
    storage_dir: Optional[Path] = None
) -> Tuple[rsa.RSAPrivateKey, rsa.RSAPublicKey, str, str]:
    """Retrieve existing RSA keypair from storage_dir or generate and persist a new one.

    Returns:
        (private_key, public_key, private_key_pem, public_key_pem)
    """
    if storage_dir is None:
        storage_dir = Path.home() / ".airbridge" / "keys"

    storage_dir = Path(storage_dir)
    storage_dir.mkdir(parents=True, exist_ok=True)

    priv_path = storage_dir / "private_key.pem"
    pub_path = storage_dir / "public_key.pem"

    if priv_path.exists() and pub_path.exists():
        priv_pem = priv_path.read_text(encoding="utf-8")
        pub_pem = pub_path.read_text(encoding="utf-8")
        priv_key = load_private_key_pem(priv_pem)
        pub_key = load_public_key_pem(pub_pem)
        return priv_key, pub_key, priv_pem, pub_pem

    # Generate new keypair
    priv_key, pub_key = generate_rsa_keypair()
    priv_pem = export_private_key_pem(priv_key)
    pub_pem = export_public_key_pem(pub_key)

    # Save to disk with restricted permissions
    priv_path.write_text(priv_pem, encoding="utf-8")
    pub_path.write_text(pub_pem, encoding="utf-8")
    try:
        os.chmod(priv_path, 0o600)
    except Exception:
        pass

    return priv_key, pub_key, priv_pem, pub_pem
