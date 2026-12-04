"""Unit tests for Air Bridge Cryptography Module."""

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from airbridge.crypto import (
    generate_rsa_keypair,
    export_private_key_pem,
    export_public_key_pem,
    load_private_key_pem,
    load_public_key_pem,
    get_fingerprint,
    encrypt_hybrid,
    decrypt_hybrid,
    get_or_create_keypair,
)


def test_rsa_key_generation_and_serialization():
    priv_key, pub_key = generate_rsa_keypair(key_size=2048)
    assert isinstance(priv_key, rsa.RSAPrivateKey)
    assert isinstance(pub_key, rsa.RSAPublicKey)

    priv_pem = export_private_key_pem(priv_key)
    pub_pem = export_public_key_pem(pub_key)

    assert "BEGIN PRIVATE KEY" in priv_pem
    assert "BEGIN PUBLIC KEY" in pub_pem

    reloaded_priv = load_private_key_pem(priv_pem)
    reloaded_pub = load_public_key_pem(pub_pem)

    assert reloaded_priv.key_size == 2048
    assert reloaded_pub.key_size == 2048


def test_fingerprint():
    _, pub_key = generate_rsa_keypair()
    pub_pem = export_public_key_pem(pub_key)
    fp = get_fingerprint(pub_pem)
    assert fp.startswith("node_")
    assert len(fp) == 21  # 'node_' + 16 hex chars


def test_hybrid_encryption_decryption():
    alice_priv, alice_pub = generate_rsa_keypair()
    bob_priv, bob_pub = generate_rsa_keypair()

    bob_pub_pem = export_public_key_pem(bob_pub)

    message = "Secret offline P2P message: Hello Bob from Alice!"

    # Alice encrypts message for Bob using Bob's RSA public key
    payload = encrypt_hybrid(message, bob_pub_pem)

    assert "encrypted_aes_key" in payload
    assert "nonce" in payload
    assert "ciphertext" in payload

    # Bob decrypts message using Bob's RSA private key
    decrypted = decrypt_hybrid(payload, bob_priv)
    assert decrypted == message


def test_decryption_with_wrong_key_fails():
    alice_priv, alice_pub = generate_rsa_keypair()
    bob_priv, bob_pub = generate_rsa_keypair()
    charlie_priv, charlie_pub = generate_rsa_keypair()

    bob_pub_pem = export_public_key_pem(bob_pub)
    payload = encrypt_hybrid("Confidential", bob_pub_pem)

    # Charlie attempts to decrypt Bob's message
    with pytest.raises(ValueError):
        decrypt_hybrid(payload, charlie_priv)


def test_tampered_ciphertext_fails():
    _, bob_pub = generate_rsa_keypair()
    bob_priv, _ = generate_rsa_keypair()

    bob_pub_pem = export_public_key_pem(bob_pub)
    payload = encrypt_hybrid("Integrity Test", bob_pub_pem)

    # Tamper with ciphertext
    corrupted_payload = dict(payload)
    corrupted_payload["ciphertext"] = "AAAA" + payload["ciphertext"][4:]

    with pytest.raises(ValueError):
        decrypt_hybrid(corrupted_payload, bob_priv)


def test_get_or_create_keypair(tmp_path):
    storage = tmp_path / "keys"
    priv, pub, priv_pem, pub_pem = get_or_create_keypair(storage)

    assert (storage / "private_key.pem").exists()
    assert (storage / "public_key.pem").exists()

    # Second call should load existing keys from disk
    priv2, pub2, priv_pem2, pub_pem2 = get_or_create_keypair(storage)
    assert priv_pem == priv_pem2
    assert pub_pem == pub_pem2
