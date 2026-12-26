"""Which paths cross a network, read from the mount table and never by asking the filesystem."""

from __future__ import annotations

from pathlib import Path

from rsched.core import netmounts

TABLE = r"""/dev/sda1 / ext4 rw 0 0
/dev/sdb2 /mnt/ntfs fuseblk rw 0 0
box:/ /mnt/box fuse.sshfs rw 0 0
box:/deep /mnt/box/a\040share/deep nfs4 rw 0 0
torn
"""


def test_network_mounts_are_the_network_and_fuse_ones_deepest_first(tmp_path):
    table = tmp_path / "mounts"
    table.write_text(TABLE, encoding="utf-8")
    assert netmounts.network_mounts(table) == (
        Path("/mnt/box/a share/deep"), Path("/mnt/box"))


def test_an_unreadable_mount_table_makes_every_path_local(tmp_path):
    assert netmounts.network_mounts(tmp_path / "absent") == ()


def test_a_path_is_on_a_network_at_or_under_a_mount_and_not_beside_it():
    mounts = (Path("/mnt/box"),)
    assert netmounts.on_network(Path("/mnt/box"), mounts)
    assert netmounts.on_network(Path("/mnt/box/a/b"), mounts)
    assert not netmounts.on_network(Path("/mnt/boxes/a"), mounts)
