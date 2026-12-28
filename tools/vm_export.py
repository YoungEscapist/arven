"""Receive one applied Nith source through a private, explicitly enabled QEMU port."""
import hashlib
import os
from pathlib import Path
import re
import socket
import subprocess as sp
import tempfile

from . import arm64_runtime, image, personal, vm_runtime


HEADER = re.compile(rb"NIXITH-EXPORT-1\t([1-9][0-9]{0,6})\t([0-9a-f]{64})\t([0-9a-f]{64})\t([0-9a-f]{64})")
DONE = b"NIXITH-EXPORT-DONE\n"
SKIPPED = b"NIXITH-EXPORT-SKIPPED\n"
LIMIT = personal.MAX + 256


def unpack(data):
    header, newline, body = data.partition(b"\n")
    match = HEADER.fullmatch(header)
    if not match or not newline or len(data) > LIMIT:
        raise ValueError("invalid project export header")
    size = int(match[1])
    if size > personal.MAX or body[size:] != DONE:
        raise ValueError("incomplete project export, finish with off")
    source = body[:size]
    if hashlib.sha256(source).hexdigest().encode() != match[2]:
        raise ValueError("exported source checksum mismatch")
    return source, match[3].decode(), match[4].decode()


def receive(stream):
    data = bytearray()
    while True:
        chunk = stream.recv(65536)
        if not chunk:
            return bytes(data)
        if len(data) + len(chunk) > LIMIT:
            raise ValueError("project export exceeds the 2 MiB source limit")
        data.extend(chunk)


def run(directory, *, target="x86_64-linux", personal=False, software=False):
    if target == arm64_runtime.TARGET:
        meta = arm64_runtime.validate(directory, personal=personal)
        command = arm64_runtime.qemu(directory / "Image", directory / "initrd", interactive=True,
                                     executable=arm64_runtime.local_qemu(image.source), software=software)
        transport = "virtio-serial-device"
    elif target == "x86_64-linux":
        meta = vm_runtime.validate(directory)
        command = vm_runtime.machine(directory, False, interactive=True)
        transport = "virtio-serial-pci"
    else:
        raise ValueError(f"unsupported export target: {target}")
    host, port = socket.socketpair()
    with host, port:
        command += ["-device", f"{transport},id=transfer",
                    "-chardev", f"socket,id=project,fd={port.fileno()}",
                    "-device", "virtserialport,bus=transfer.0,nr=1,chardev=project,name=org.nixith.export"]
        print(f"Linux {meta['kernel']} · ninit · {target} · offline · export", flush=True)
        with sp.Popen(command, pass_fds=(port.fileno(),)) as process:
            port.close()
            try:
                data = receive(host)
            except BaseException:
                process.kill()
                raise
            if process.wait():
                raise RuntimeError("VM stopped abnormally, no project saved")
    return data


def prepare(destination):
    directory = Path(os.path.abspath(destination))
    if not str(directory).isprintable() or os.path.lexists(directory):
        raise ValueError(f"choose a new export directory: {directory}")
    if not directory.parent.is_dir():
        raise ValueError("the parent of the export directory must already exist")
    return directory


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(parent_fd, destination, work, data, *, target="x86_64-linux"):
    """Only the Nith text comes from the guest. The initial six auxiliary inputs stay pinned."""
    source, lock, graph = unpack(data)
    entry = work / "project/system.nith"
    entry.write_bytes(source)
    # No imports, paths to other locks, arbitrary extra files, or host execution.
    request = image.project_requests(entry)
    if request[0] != target:
        raise ValueError(f"expected {target}, found {request[0]} in the exported project")
    export = work / "config"
    image.run(image.nith, "system", entry, export)
    image.check_personal(entry, export, work=work, target=target, request=request)
    if image.sha(export / "nit.lock") != lock or image.sha(export / "services/plan") != graph:
        raise ValueError("host and guest disagree on packages or services")
    if not os.path.samestat(destination.parent.lstat(), os.fstat(parent_fd)):
        raise ValueError("export parent changed while the guest was running")
    # Keep a pinned parent even if it is renamed between the check and publication.
    parent = Path(f"/proc/self/fd/{parent_fd}")
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        stage = Path(tmp) / "project"
        personal.snapshot(entry, stage)
        for file in ("system.nith", "catalog.lock", *("etc/" + n for n in personal.ETC), "etc", "."):
            sync(stage / file)
        image.publish(stage, parent / destination.name)
        try:
            os.fsync(parent_fd)
        except OSError as error:
            raise OSError(f"{destination} was published but durability is unconfirmed: {error}") from error
    return destination / "system.nith"


def launch(directory, destination, work, *, target="x86_64-linux", custom=False, software=False):
    with personal.directory(destination.parent) as parent:
        if not os.access(".", os.W_OK | os.X_OK, dir_fd=parent):
            raise ValueError(f"cannot create a project in {destination.parent}")
        print(f"Новый проект после nixith export и off — {destination}", flush=True)
        data = run(directory, target=target, personal=custom, software=software)
        if not data:
            raise ValueError("the VM stopped without an export shutdown marker, no files saved")
        if data == SKIPPED:
            print("Экспорт не запрашивался. Файлы не созданы.")
            return 0
        result = save(parent, destination, work, data, target=target)
        print(f"Saved {result}")
        return 0
