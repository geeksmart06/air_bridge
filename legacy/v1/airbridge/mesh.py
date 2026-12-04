"""Bluetooth Mesh Networking & Routing Module for Air Bridge.

Implements P2P node discovery, BLE & dual-mode socket hybrid transport,
and blind multi-hop mesh routing with duplicate suppression.
"""

import asyncio
import json
import logging
import socket
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Callable, Set, Tuple

from airbridge.crypto import get_fingerprint

logger = logging.getLogger("airbridge.mesh")

AIRBRIDGE_MESH_PORT = 42424
DEFAULT_TTL = 5
HEARTBEAT_INTERVAL = 5.0
PEER_TIMEOUT = 18.0


@dataclass
class PeerInfo:
    node_id: str
    username: str
    public_key_pem: str
    address: str  # e.g., '127.0.0.1:42424' or BLE UUID/MAC
    hop_count: int = 1
    last_seen: float = field(default_factory=time.time)
    is_direct: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MeshPacket:
    msg_id: str
    packet_type: str  # 'DISCOVERY', 'HANDSHAKE', 'CHAT', 'ACK'
    sender_id: str
    sender_name: str
    recipient_id: str  # 'BROADCAST' or specific node_id
    encrypted_payload: Optional[Dict[str, str]] = None
    public_key_pem: Optional[str] = None
    ttl: int = DEFAULT_TTL
    timestamp: float = field(default_factory=time.time)
    relay_path: List[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, json_str: str) -> "MeshPacket":
        data = json.loads(json_str)
        return cls(**data)


class MeshRouter:
    """Core Mesh Router managing peers, packet routing, and blind relaying."""

    def __init__(
        self,
        node_id: str,
        username: str,
        public_key_pem: str,
        listen_port: int = AIRBRIDGE_MESH_PORT,
    ):
        self.node_id = node_id
        self.username = username
        self.public_key_pem = public_key_pem
        self.listen_port = listen_port

        self.peers: Dict[str, PeerInfo] = {}  # node_id -> PeerInfo
        self.direct_neighbors: Set[str] = set()  # set of node_ids that are direct physical links
        self.neighbor_addresses: Dict[str, str] = {}  # node_id -> ip:port
        self.seen_messages: Set[str] = set()  # msg_id set for loop prevention

        # Callbacks for UI integration
        self.on_peer_discovered_cb: Optional[Callable[[PeerInfo], None]] = None
        self.on_peer_lost_cb: Optional[Callable[[str], None]] = None
        self.on_message_received_cb: Optional[Callable[[MeshPacket], None]] = None

        self._running = False
        self._server_transport = None
        self._loop_tasks: List[asyncio.Task] = []

    def register_callbacks(
        self,
        on_peer_discovered: Optional[Callable[[PeerInfo], None]] = None,
        on_peer_lost: Optional[Callable[[str], None]] = None,
        on_message_received: Optional[Callable[[MeshPacket], None]] = None,
    ):
        self.on_peer_discovered_cb = on_peer_discovered
        self.on_peer_lost_cb = on_peer_lost
        self.on_message_received_cb = on_message_received

    def create_packet(
        self,
        packet_type: str,
        recipient_id: str,
        encrypted_payload: Optional[Dict[str, str]] = None,
    ) -> MeshPacket:
        return MeshPacket(
            msg_id=str(uuid.uuid4()),
            packet_type=packet_type,
            sender_id=self.node_id,
            sender_name=self.username,
            recipient_id=recipient_id,
            encrypted_payload=encrypted_payload,
            public_key_pem=self.public_key_pem if packet_type in ("DISCOVERY", "HANDSHAKE") else None,
            ttl=DEFAULT_TTL,
            timestamp=time.time(),
            relay_path=[self.node_id],
        )

    def process_incoming_packet(self, packet: MeshPacket, sender_addr: str) -> List[MeshPacket]:
        """Process an incoming mesh packet.

        Returns a list of packets to be forwarded (relayed).
        """
        # 1. Deduplication / Loop prevention
        if packet.msg_id in self.seen_messages:
            return []
        self.seen_messages.add(packet.msg_id)

        # Ignore self-sent packets
        if packet.sender_id == self.node_id:
            return []

        relayed_packets: List[MeshPacket] = []

        # 2. Peer Discovery / Tracking
        hop_count = len(packet.relay_path)
        is_direct = (hop_count == 1)

        if packet.public_key_pem:
            peer_info = PeerInfo(
                node_id=packet.sender_id,
                username=packet.sender_name,
                public_key_pem=packet.public_key_pem,
                address=sender_addr if is_direct else self.neighbor_addresses.get(packet.relay_path[-1], sender_addr),
                hop_count=hop_count,
                last_seen=time.time(),
                is_direct=is_direct,
            )
            is_new = packet.sender_id not in self.peers
            self.peers[packet.sender_id] = peer_info

            if is_direct:
                self.direct_neighbors.add(packet.sender_id)
                self.neighbor_addresses[packet.sender_id] = sender_addr

            if is_new and self.on_peer_discovered_cb:
                self.on_peer_discovered_cb(peer_info)

        # 3. Handle packet if intended for us or broadcast
        if packet.recipient_id == self.node_id or packet.recipient_id == "BROADCAST":
            if packet.packet_type == "CHAT" and self.on_message_received_cb:
                self.on_message_received_cb(packet)
            elif packet.packet_type == "DISCOVERY":
                # Reply with handshake packet
                reply = self.create_packet("HANDSHAKE", recipient_id=packet.sender_id)
                relayed_packets.append(reply)

        # 4. Blind Relay Logic
        # If the packet is not addressed exclusively to us and TTL is valid, blind-relay it
        if packet.recipient_id != self.node_id and packet.ttl > 1:
            relayed = MeshPacket(
                msg_id=packet.msg_id,
                packet_type=packet.packet_type,
                sender_id=packet.sender_id,
                sender_name=packet.sender_name,
                recipient_id=packet.recipient_id,
                encrypted_payload=packet.encrypted_payload,  # Left untouched / encrypted
                public_key_pem=packet.public_key_pem,
                ttl=packet.ttl - 1,
                timestamp=packet.timestamp,
                relay_path=packet.relay_path + [self.node_id],
            )
            relayed_packets.append(relayed)

        return relayed_packets

    async def start(self):
        """Start the async network engine."""
        self._running = True
        logger.info(f"Starting AirBridge Mesh Engine for node {self.node_id} ({self.username})")

        # Start socket listener protocol
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(
            lambda: MeshDatagramProtocol(self),
            local_addr=("0.0.0.0", self.listen_port),
            allow_broadcast=True,
        )
        self._server_transport = transport

        # Launch periodic tasks
        self._loop_tasks.append(asyncio.create_task(self._discovery_loop()))
        self._loop_tasks.append(asyncio.create_task(self._peer_cleanup_loop()))

    async def stop(self):
        """Stop the async network engine."""
        self._running = False
        for task in self._loop_tasks:
            task.cancel()
        if self._server_transport:
            self._server_transport.close()
        logger.info(f"Stopped AirBridge Mesh Engine for node {self.node_id}")

    async def _discovery_loop(self):
        """Broadcast discovery packets periodically."""
        while self._running:
            try:
                packet = self.create_packet("DISCOVERY", recipient_id="BROADCAST")
                await self.broadcast_packet(packet)
            except Exception as e:
                logger.error(f"Error in discovery loop: {e}")
            await asyncio.sleep(HEARTBEAT_INTERVAL)

    async def _peer_cleanup_loop(self):
        """Clean up stale peers."""
        while self._running:
            now = time.time()
            stale = [nid for nid, p in self.peers.items() if (now - p.last_seen) > PEER_TIMEOUT]
            for nid in stale:
                del self.peers[nid]
                self.direct_neighbors.discard(nid)
                self.neighbor_addresses.pop(nid, None)
                if self.on_peer_lost_cb:
                    self.on_peer_lost_cb(nid)
            await asyncio.sleep(5.0)

    async def broadcast_packet(self, packet: MeshPacket):
        """Broadcast packet to LAN broadcast address and known neighbor nodes."""
        if not self._server_transport:
            return

        self.seen_messages.add(packet.msg_id)
        data = packet.to_json().encode("utf-8")

        # 1. UDP Broadcast to local network
        try:
            self._server_transport.sendto(data, ("<broadcast>", self.listen_port))
        except Exception:
            pass

        # 2. Direct unicast to known direct neighbor addresses
        for addr_str in set(self.neighbor_addresses.values()):
            try:
                host, port = addr_str.split(":")
                self._server_transport.sendto(data, (host, int(port)))
            except Exception:
                pass

    async def send_direct_or_relay(self, packet: MeshPacket):
        """Send packet to recipient either directly or via mesh relay."""
        self.seen_messages.add(packet.msg_id)
        await self.broadcast_packet(packet)


class MeshDatagramProtocol(asyncio.DatagramProtocol):
    """Asyncio UDP datagram protocol handling mesh packet transport."""

    def __init__(self, router: MeshRouter):
        self.router = router
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport
        # Enable broadcast sending on socket
        sock = transport.get_extra_info("socket")
        if sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

    def datagram_received(self, data: bytes, addr: Tuple[str, int]):
        try:
            addr_str = f"{addr[0]}:{addr[1]}"
            json_str = data.decode("utf-8")
            packet = MeshPacket.from_json(json_str)

            # Process packet and get any packets to relay/forward
            to_relay = self.router.process_incoming_packet(packet, addr_str)

            for relay_pkt in to_relay:
                asyncio.create_task(self.router.broadcast_packet(relay_pkt))
        except Exception as e:
            logger.debug(f"Failed to parse incoming datagram from {addr}: {e}")
