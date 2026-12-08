# CODEX START
import argparse
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import tempfile
import time

from cache_trace import load_trace, verify_lru


ROOT = Path(__file__).resolve().parents[1]


def read_prompt(process, reader, log, timeout):
    deadline = time.monotonic() + timeout
    tail = b""
    while not tail.endswith(b"$ "):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not reader.select(remaining):
            raise TimeoutError(f"xv6 prompt timeout, see {log.name}")
        chunk = os.read(process.stdout.fileno(), 65536)
        if not chunk:
            raise RuntimeError(f"QEMU stopped, see {log.name}")
        log.write(chunk)
        tail = (tail + chunk)[-1024:]
    return tail


def run_guest(image, command, log, marker, timeout):
    # 대상 프로세스의 순차 읽기를 재생할 수 있도록 vCPU 하나를 사용합니다.
    args = ["qemu-system-riscv64", "-machine", "virt", "-bios", "none", "-kernel",
            str(ROOT / "kernel/kernel"), "-m", "128M", "-smp", "1", "-nographic",
            "-global", "virtio-mmio.force-legacy=false", "-drive",
            f"file={image},if=none,format=raw,id=x0", "-device",
            "virtio-blk-device,drive=x0,bus=virtio-mmio-bus.0"]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as process, selectors.DefaultSelector() as reader:
        reader.register(process.stdout, selectors.EVENT_READ)
        try:
            read_prompt(process, reader, log, 30)
            process.stdin.write((command + "\n").encode())
            process.stdin.flush()
            tail = read_prompt(process, reader, log, timeout)
            if marker not in tail:
                raise RuntimeError(f"missing {marker.decode()}, see {log.name}")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main():
    parser = argparse.ArgumentParser(description="Record a boot and one xv6 cachework run.")
    parser.add_argument("scenario", choices=("scan", "interleaved", "reuse", "phase"))
    parser.add_argument("--rounds", type=int, default=48)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--parts", type=int, default=8)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--format", choices=("ct", "lecture"), default="ct")
    args = parser.parse_args()
    if not (1 <= args.rounds <= 256 and 0 <= args.seed <= 99999 and 4 <= args.parts <= 16):
        parser.error("expected rounds 1–256, seed 0–99999, parts 4–16")
    command = f"cachework {args.scenario} {args.rounds} {args.seed} {args.parts}"
    if args.format == "lecture":
        command += " lecture"
    with args.output.open("xb") as output, tempfile.TemporaryDirectory(prefix="xv6-cachetrace-") as temp:
        disk = Path(temp) / "cachework.img"
        shutil.copyfile(ROOT / "fs.img", disk)
        run_guest(disk, "cachework prep", output, b"CACHEWORK PREPARED", 120)
        # 준비용 쓰기의 캐시 상태를 제거하도록 같은 이미지를 새로 부팅합니다.
        run_guest(disk, command, output, b"CACHEWORK DONE", 180)
    trace = load_trace(args.output, args.format)
    verify_lru(trace)
    print(f"{args.output}: {len(trace.reads)} reads; LRU replay verified")


if __name__ == "__main__":
    main()
# CODEX END
