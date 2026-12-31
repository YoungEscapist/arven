"""Bundle the standalone Nith compiler and four public reference exports, never a PAM stack."""
from pathlib import Path
import shutil

import access_choice as choice
import access_review as review
import access_details as details
import access_policy
import access_project as project
import image

SOURCE = Path(__file__).resolve().parents[1] / "boot/access-select"


def export(work, root, args, provider, full, accounts):
    doas = provider == "doas-rs"
    if full:
        policy = project.SERVICE_POLICY if doas else project.SUDO_POLICY
        source = policy.read_bytes()
        if details.sha(source) != details.EXPECTED[provider][b"etc/nixith/allow.nith"]:
            raise ValueError("unreviewed lab graph source")
        graph = details.SERVICE_PLAN if doas else details.CONTROLLER_PLAN
    else:
        source = choice.example(provider)
        graph = choice.EMPTY_BOOT
    entry = work / "public/input.nith"
    entry.write_bytes(source)
    folder = root / "expected" / provider / ("full" if full else "compact")
    files = project.export(entry, folder, args.nith, args.ninit, accounts)
    if details.sha(files["services/plan"]) != graph:
        raise ValueError("unexpected Access Lab reference graph")
    verified = access_policy.verify_policy(files["etc/nixith/access.plan"], args.engine,
                                            passwd=folder / "etc/passwd")
    expected = (project.DENY_SHELL, project.DIAGNOSTIC) if full and doas else (project.DIAGNOSTIC,)
    if (verified.provider, verified.rules) != (provider, expected):
        raise ValueError("unexpected Access Lab reference rule")
    for path in [folder, *folder.rglob("*")]:
        path.chmod(0o555 if path.is_dir() else 0o444)


def build(work, args):
    root = work / "selection"
    for name in ("bin", "etc/nixith", "dev", "proc", "sys", "run", "project/etc"):
        (root / name).mkdir(parents=True)
    (work / "public/etc").mkdir(parents=True)
    accounts = {name: (project.CONFIG / "etc" / name).read_bytes() for name in ("passwd", "group")}
    for name, value in accounts.items():
        for directory in (root / "etc", root / "project/etc", work / "public/etc"):
            (directory / name).write_bytes(value)
    for provider in choice.NAMES:
        (root / "expected" / provider).mkdir(parents=True)
        for full in (False, True):
            export(work, root, args, provider, full, accounts)
    shutil.copyfile(SOURCE / "review", root / "bin/review")
    (root / "bin/review").chmod(0o755)
    image.trusted_program(root, args.nith, "bin/nith", runtime="selection")
    output = boot_files(work, args, root, choice.IMAGE)
    choice.inspect(output)
    return output


def build_review(work, args):
    root = work / "review"
    for name in ("bin", "etc/nixith", "dev", "proc", "sys", "run", "project"):
        (root / name).mkdir(parents=True)
    image.trusted_program(root, args.reviewer, "bin/review", runtime="selection")
    # r3–r8 archives can contribute menu or selector guests, but not the old
    # reviewer. Check the actual staged binary, including a --reviewer override.
    reviewer = (root / "bin/review").read_bytes()
    if not all(token in reviewer for token in (b"audit-diff", b"audit-compare")):
        raise ValueError("the review guest must support --audit-diff and --audit-compare")
    _, probe = access_policy.run([args.engine], b"review 1 1 2 1 1 1 1 2 2\nreview 1 1 1 0 1 1\n")
    if probe != b"13\n14\n":
        raise ValueError("Rattle audit probe failed")
    image.trusted_program(root, args.engine, "bin/access-rattle", runtime="selection")
    output = boot_files(work, args, root, review.IMAGE)
    review.inspect(output)
    return output


def boot_files(work, args, root, filename):
    for source, target in ((args.busybox, "bin/busybox"), (SOURCE / "init", "init"),
                           (SOURCE.parent / "final", "bin/final")):
        shutil.copyfile(source, root / target)
        (root / target).chmod(0o755)
    (root / "bin/sh").symlink_to("busybox")
    (root / "bin/ninitctl").symlink_to("ninit")
    image.trusted_program(root, args.ninit, "bin/ninit", runtime="selection")
    services = root / "etc/nixith/services"
    image.run(args.nith, "compile", SOURCE.parent / "nith-review.nith", services)
    image.run(args.ninit, "--check", services)
    output = work / filename
    image.cpio(root, output)
    return output
