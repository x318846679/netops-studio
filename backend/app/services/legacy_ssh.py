"""为仅支持老旧 SSH 算法的设备补齐 paramiko 已移除的协商算法。

paramiko 5.x 移除了 ``diffie-hellman-group1-sha1``、
``diffie-hellman-group-exchange-sha1`` 与 ``ssh-rsa`` 主机密钥算法，而内网
老旧设备（老版本交换机、老工控终端等）往往只提供这些算法，连接会报：

    no matching key exchange method found.
    Their offer: diffie-hellman-group-exchange-sha1,diffie-hellman-group1-sha1

这里以子类补回对应实现并注册到 :class:`paramiko.transport.Transport`：

- KEX 追加到客户端算法列表**末尾**：新设备仍优先协商现代算法，行为不变；
- 只有对端仅支持老算法时才会落入这些实现；
- ssh-rsa 主机密钥校验仅在显式启用时参与协商，签名哈希按 RFC 4253 使用 SHA-1。

该模块在 ``remote_service`` 导入时执行注册（幂等，可安全重复导入）。
"""
from __future__ import annotations

from hashlib import sha1

from cryptography.hazmat.primitives import hashes
from paramiko import RSAKey
from paramiko.kex_gex import KexGexSHA256
from paramiko.kex_group14 import KexGroup14SHA256
from paramiko.transport import Transport

#: RFC 2409 第二 Oakley 群 / RFC 4253 §8.1 的 1024 位 MODP 素数（即 group1）。
_OAKLEY_GROUP2_P = (
    0xFFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DDEF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7EDEE386BFB5A899FA5AE9F24117C4B1FE649286651ECE65381FFFFFFFFFFFFFFFF
)

_OAKLEY_GROUP2_G = 2


class KexGexSHA1(KexGexSHA256):
    """diffie-hellman-group-exchange-sha1（与 SHA-256 版仅哈希不同）。

    老旧设备通常只有 1024 位素数，最小位数需放宽到 1024（新版默认 2048 会导致
    GEX 请求被设备拒绝）。
    """

    name = "diffie-hellman-group-exchange-sha1"
    hash_algo = sha1
    min_bits = 1024
    max_bits = 8192
    preferred_bits = 2048


class KexGroup1SHA1(KexGroup14SHA256):
    """diffie-hellman-group1-sha1：1024 位固定群 + SHA-1。"""

    P = _OAKLEY_GROUP2_P
    G = _OAKLEY_GROUP2_G
    name = "diffie-hellman-group1-sha1"
    hash_algo = sha1


class SSHRSAHostKey(RSAKey):
    """ssh-rsa 主机密钥：签名哈希按算法名映射，兼容 SHA-1 的 ssh-rsa。"""

    name = "ssh-rsa"
    HASHES = {
        "ssh-rsa": hashes.SHA1,
        "rsa-sha2-256": hashes.SHA256,
        "rsa-sha2-512": hashes.SHA512,
    }


#: 旧算法放在列表末尾：服务端同时支持新旧算法时仍协商现代算法。
LEGACY_KEX_ALGORITHMS = (
    "diffie-hellman-group-exchange-sha1",
    "diffie-hellman-group1-sha1",
)
LEGACY_HOST_KEY_ALGORITHMS = ("ssh-rsa",)


def register_legacy_ssh_algorithms() -> None:
    """把遗留算法注册进 paramiko Transport（幂等）。"""
    for name, kex_cls in (
        ("diffie-hellman-group-exchange-sha1", KexGexSHA1),
        ("diffie-hellman-group1-sha1", KexGroup1SHA1),
    ):
        Transport._kex_info[name] = kex_cls
    Transport._key_info["ssh-rsa"] = SSHRSAHostKey

    for name in LEGACY_KEX_ALGORITHMS:
        if name not in Transport._preferred_kex:
            Transport._preferred_kex = (*Transport._preferred_kex, name)
    for name in LEGACY_HOST_KEY_ALGORITHMS:
        if name not in Transport._preferred_keys:
            Transport._preferred_keys = (*Transport._preferred_keys, name)


register_legacy_ssh_algorithms()
