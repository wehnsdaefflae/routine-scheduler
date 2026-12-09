#!/bin/sh
# Builds the micro-VM guest the engine boots per selected util call (docs/sandboxing.md
# § Micro-VM isolation): Debian's own cloud kernel (virtio-pci, virtiofs and FUSE built in) and
# an initramfs holding only a static busybox, the guest init and the four modules the kernel
# keeps outside itself. Everything else the guest runs — the interpreter, uv, the util library —
# is the engine image's own tree, shared read-only per call, so the guest never drifts from it.
# Usage: build-guest.sh <out-dir> <init-script>   (run as root during the image build)
set -eu
OUT=$1
INIT=$2
WORK=$(mktemp -d)
cd "$WORK"
KPKG=$(apt-cache depends linux-image-cloud-amd64 | awk '/Depends: linux-image-[0-9]/{print $2; exit}')
apt-get download -q "$KPKG" busybox-static
dpkg-deb -x linux-image-*.deb k
dpkg-deb -x busybox-static_*.deb b
mkdir -p "$OUT" root/.vm/mod root/proc root/sys root/dev root/tmp root/run root/etc root/home
cp k/boot/vmlinuz-* "$OUT/vmlinuz"
cp b/usr/bin/busybox root/.vm/busybox
cp "$INIT" root/init
chmod 0755 root/init root/.vm/busybox
i=1
for m in net/core/failover drivers/net/net_failover drivers/net/virtio_net fs/overlayfs/overlay; do
  xz -dc "$(find k -path "*/kernel/$m.ko.xz")" > "root/.vm/mod/$i-$(basename "$m").ko"
  i=$((i + 1))
done
(cd root && find . | cpio -o -H newc --quiet | gzip -9) > "$OUT/initramfs.cpio.gz"
echo "$KPKG" > "$OUT/kernel-package"
cd / && rm -rf "$WORK"
