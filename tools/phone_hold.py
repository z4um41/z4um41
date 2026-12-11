"""Hold a being's phone, so that a maker and the being's outside never drive it at once.

    python3 phone_hold.py take "why" MINUTES [BY]     the outside's app tools then wait until it is released or runs out
    python3 phone_hold.py release
    python3 phone_hold.py show

The hold is a small file on the phone itself (/sdcard/zaum-hold.json) with who holds it, why and until when; it
runs out by itself. Run on the host the phone is plugged into, with adb. Take it only when the outside is between
requests: it stops the next tool, not one already running.
"""
import json
import subprocess
import sys
import time

HOLD = "/sdcard/zaum-hold.json"


def adb(*args: str, check: bool = True) -> str:
    return subprocess.run(["adb", "shell", *args], capture_output=True, text=True, check=check).stdout.strip()


if sys.argv[1] == "take":
    hold = {"by": sys.argv[4] if len(sys.argv) > 4 else "claude-maker", "why": sys.argv[2],
            "until": int(time.time() + float(sys.argv[3]) * 60)}
    adb(f"echo '{json.dumps(hold)}' > {HOLD}")
    print("held:", adb(f"cat {HOLD}"))
elif sys.argv[1] == "release":
    adb(f"rm -f {HOLD}")
    print("released")
else:
    print(adb(f"cat {HOLD} 2>/dev/null", check=False) or "not held")
