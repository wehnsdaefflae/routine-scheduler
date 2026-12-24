"""Runs INSIDE a micro-VM guest: the one util call `call.json` describes, its result as files.

Copied into the call's control share by `microvm.prepare` and started by the guest init
(`deploy/microvm/init`) with the image's own interpreter, `-I -S`: standard library only. The
ORDER of the files is the protocol the host launcher (`launch.py`) reads — `started` before the
command runs (absent after the guest stops, the call never began), `rc` once it ended, `done`
last and after a sync, so a guest that died mid-write cannot look finished.
"""

import json
import os
import subprocess
import sys
from pathlib import Path


def main(ctl: Path) -> int:
    """Run the call as the host's uid — never as the guest's root, who could undo a mount."""
    call = json.loads((ctl / "call.json").read_text(encoding="utf-8"))
    uid, gid = int(call["uid"]), int(call["gid"])

    def drop() -> None:
        if os.getuid() == 0:
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)

    (ctl / "started").write_text("1", encoding="utf-8")
    with (ctl / "stdout").open("wb") as out, (ctl / "stderr").open("wb") as err:
        try:
            rc = subprocess.call(call["cmd"], env=call["env"], cwd=call["cwd"],
                                 stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                 preexec_fn=drop)
        except OSError as exc:
            err.write(f"the call could not start in the guest: {exc}\n".encode())
            rc = 2
    (ctl / "rc").write_text(str(rc), encoding="utf-8")
    os.sync()
    (ctl / "done").write_text("1", encoding="utf-8")
    os.sync()
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
