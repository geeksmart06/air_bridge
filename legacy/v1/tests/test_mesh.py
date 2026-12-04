"""Unit tests for Air Bridge Mesh Network Routing & Blind Relay Logic."""

import pytest
from airbridge.crypto import generate_rsa_keypair, export_public_key_pem, encrypt_hybrid, decrypt_hybrid, get_fingerprint
from airbridge.mesh import MeshRouter, MeshPacket, PeerInfo


def test_packet_json_serialization():
    pkt = MeshPacket(
        msg_id="test-123",
        packet_type="CHAT",
        sender_id="node_alice",
        sender_name="Alice",
        recipient_id="node_bob",
        encrypted_payload={"encrypted_aes_key": "key123", "nonce": "n123", "ciphertext": "c123"},
        ttl=5,
    )

    json_str = pkt.to_json()
    reconstituted = MeshPacket.from_json(json_str)

    assert reconstituted.msg_id == "test-123"
    assert reconstituted.packet_type == "CHAT"
    assert reconstituted.sender_id == "node_alice"
    assert reconstituted.recipient_id == "node_bob"
    assert reconstituted.encrypted_payload == pkt.encrypted_payload


def test_blind_relay_mesh_routing():
    """Test 3-Node Blind Relay Routing: Node A -> Node B -> Node C."""
    # 1. Setup Identities
    alice_priv, alice_pub = generate_rsa_keypair()
    bob_priv, bob_pub = generate_rsa_keypair()
    charlie_priv, charlie_pub = generate_rsa_keypair()

    alice_pub_pem = export_public_key_pem(alice_pub)
    bob_pub_pem = export_public_key_pem(bob_pub)
    charlie_pub_pem = export_public_key_pem(charlie_pub)

    alice_id = get_fingerprint(alice_pub_pem)
    bob_id = get_fingerprint(bob_pub_pem)
    charlie_id = get_fingerprint(charlie_pub_pem)

    router_a = MeshRouter(alice_id, "Alice", alice_pub_pem)
    router_b = MeshRouter(bob_id, "Bob", bob_pub_pem)
    router_c = MeshRouter(charlie_id, "Charlie", charlie_pub_pem)

    received_messages_charlie = []
    received_messages_bob = []

    router_b.register_callbacks(on_message_received=lambda pkt: received_messages_bob.append(pkt))
    router_c.register_callbacks(on_message_received=lambda pkt: received_messages_charlie.append(pkt))

    # 2. Alice encrypts message specifically for Charlie
    secret_text = "Hello Charlie! This message is relayed through Bob."
    encrypted_payload = encrypt_hybrid(secret_text, charlie_pub_pem)

    # 3. Alice creates packet targeting Charlie
    packet_a = router_a.create_packet("CHAT", recipient_id=charlie_id, encrypted_payload=encrypted_payload)

    # 4. Node B (Middle Relay) receives packet from Node A
    relayed_by_b = router_b.process_incoming_packet(packet_a, sender_addr="10.0.0.1:42424")

    # Verification on Node B:
    # - Node B should NOT treat this as a message for itself
    assert len(received_messages_bob) == 0
    # - Node B should return 1 relayed packet
    assert len(relayed_by_b) == 1

    relayed_packet = relayed_by_b[0]
    # - Node B decreased TTL by 1 (5 -> 4)
    assert relayed_packet.ttl == 4
    # - Node B appended itself to relay_path
    assert relayed_packet.relay_path == [alice_id, bob_id]
    # - Blind Relay: Node B left encrypted_payload completely untouched
    assert relayed_packet.encrypted_payload == encrypted_payload

    # 5. Node C (Destination) receives relayed packet from Node B
    relayed_by_c = router_c.process_incoming_packet(relayed_packet, sender_addr="10.0.0.2:42424")

    # Verification on Node C:
    # - Node C should receive the packet callback
    assert len(received_messages_charlie) == 1
    received_pkt = received_messages_charlie[0]
    assert received_pkt.sender_name == "Alice"

    # - Node C decrypts payload using Charlie's RSA private key
    decrypted_text = decrypt_hybrid(received_pkt.encrypted_payload, charlie_priv)
    assert decrypted_text == secret_text


def test_duplicate_message_suppression():
    """Verify nodes ignore duplicate packets to prevent routing loops."""
    router = MeshRouter("node_b", "Bob", "PEM_BOB")
    pkt = router.create_packet("DISCOVERY", recipient_id="BROADCAST")

    # First time received
    relayed_1 = router.process_incoming_packet(pkt, "127.0.0.1:42424")

    # Second time received (exact same msg_id)
    relayed_2 = router.process_incoming_packet(pkt, "127.0.0.1:42424")
    assert len(relayed_2) == 0
