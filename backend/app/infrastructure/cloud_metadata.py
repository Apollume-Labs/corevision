"""Where cloud providers offer settings and passwords to the machine itself. Never contacted."""

from collections.abc import Iterator
from ipaddress import IPv4Address, IPv6Address, IPv6Network, ip_network

_NETWORKS = (
    ip_network("169.254.169.254/32"),  # nearly all
    ip_network("fd00:ec2::/32"),  # Amazon
    ip_network("fd20:ce::254/128"),  # Google
    ip_network("100.100.100.200/32"),  # Alibaba
    ip_network("168.63.129.16/32"),  # Azure
)
_COMPATIBLE = IPv6Network("::/96")
_NAT64 = IPv6Network("64:ff9b::/96")
_PRIVATE_NAT64 = IPv6Network("64:ff9b:1::/48")


def is_cloud_metadata(address: IPv4Address | IPv6Address) -> bool:
    """Also when the address is written inside an IPv6 one."""
    return any(each in network for each in (address, *_inside(address)) for network in _NETWORKS)


def _inside(address: IPv4Address | IPv6Address) -> Iterator[IPv4Address]:
    if isinstance(address, IPv4Address):
        return
    if address.ipv4_mapped:
        yield address.ipv4_mapped
    if address.sixtofour:
        yield address.sixtofour
    b = address.packed
    if address in _COMPATIBLE or address in _NAT64 or address in _PRIVATE_NAT64:
        yield IPv4Address(b[12:])
    if address in _PRIVATE_NAT64:
        # The operator chooses the length of the prefix: 48, 56 or 64 bits (RFC 6052, 2.2).
        yield IPv4Address(b[6:8] + b[9:11])
        yield IPv4Address(b[7:8] + b[9:12])
        yield IPv4Address(b[9:13])
