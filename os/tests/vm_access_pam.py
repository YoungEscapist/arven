#!/usr/bin/env python3
"""Exercise one PAM provider at a time in isolated Linux 7.4.0 RAM guests."""
import argparse
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "tests/access"
sys.path.insert(0, str(ROOT / "tools"))
import access_policy  # noqa: E402
import access_project  # noqa: E402
from access_project import ACTION_POLICY, SERVICE_POLICY  # noqa: E402
import image  # noqa: E402
import ram_lab  # noqa: E402

PAM = Path("/nix/store/zah5j9dfq9ir1zf130rmr4h9hg83w730-linux-pam-1.7.2")
SUDO = Path("/nix/store/di5jd135d361jg5paqqc80bymysch9ij-sudo-rs-0.2.15/bin/sudo")
CRYPT = Path("/nix/store/ydzj225sm90dyypy54s31f20iidv3nw9-libxcrypt-4.5.2/lib/libcrypt.so.2")
PAIRED_LIB = ROOT / "build/libnx_policy.so"
PAIRED_PASSED = "Rust and Rattle agreed on 544 cases at each of four service starts"
SERVICE_PASSED = (
    "Linux 7.4.0 ninit",
    "manager owns listener and log, readiness, private network and cgroup confirmed",
    "different UID, wrong argv, abandoned client and invalid password refused",
    "terminal restored, caller uid unchanged, old password refused by same process",
    "same verifier, fresh PAM per request, two completed diagnostics and policy change",
    "missing report refused, next request independent",
    "partial frame and incomplete answer bounded, same verifier available",
    "pending client lost, queued connection required fresh authentication after restart",
    "started unit retired before readiness, no replay or cache after restart",
    "lost reply after stop consumed no restart and left no reusable result",
    "restart limit reached, socket removed, explicit restart and ordinary stop confirmed",
    "complete",
)
PINS = {
    SUDO: "4effb3109c90061308a5701ca8344561301d504011c8bf5a6d03daa4c3f5fe24",
    PAM / "sbin/unix_chkpwd": "ec26a191e938d3c950a0e7891662f7fc38564af67c6933d849353963fee8f081",
    PAM / "lib/libpam.so.0": "979fe39e29f3e750c36b177f9a563fbfce0ced408023be5d8b338592a2846af2",
    PAM / "lib/security/pam_unix.so": "333ef61cd09cb9989d8e47dd38a9a8d71dcbe8cfe8715c508b1000ce4a6df500",
    PAM / "lib/security/pam_deny.so": "edf7adf1565d34a7b4350df8aa057a200444e975ff2b2e573f50c02bcfba2349",
    CRYPT: "e8ad141772afcfb46ec151e8cbbaf429a7573e7a929947ee7a597204eb970cab",
}
PASSED = (
    "Linux 7.4.0 ninit",
    "PAM login and session lifecycle, wrong password and expired account rejected",
    "NoNewPrivs session stayed unprivileged",
    "locked login, empty token and expired account denied",
    "PAM account and open-session refusals blocked the action",
    "sudo-rs exact action uid=0 gid=0 path=/bin NX_FOREIGN=absent fd9=closed",
    "extra argument, other action and cached authentication denied",
    "provider without PAM denied, independent login still available",
    "restored provider required fresh authentication",
    "login failures and session events logged without the test secret",
    "complete",
)


DOAS_PASSED = (
    "Linux 7.4.0 ninit",
    "no set-ID helpers, no sudo or action binary, caller NoNewPrivs",
    "peer uid and exact policy checked before the prompt",
    "verified once, fresh prompt, caller uid=1000 unchanged",
    "empty, invalid, oversized and locked credentials rejected",
    "expired account, denied account and unavailable provider rejected",
    "changed policy and stale uid failed before PAM",
    "restored provider required fresh authentication, login independent",
    "no test secret in journal or results",
    "complete",
)


ACTION_PASSED = (
    "Linux 7.4.0 ninit",
    "diagnostic initially stopped, control and private result inaccessible to caller, no set-ID or sudo",
    "foreign uid, legacy request, bad input, extra argument and shell denied before PAM",
    "terminal password hidden, one completed unit, caller uid=1000 unchanged",
    "successful oneshot exit without a diagnostic report denied",
    "abandoned socket retired, overlap refused and interruption after PAM caused no action",
    "interruptions before start, after start and after stop recovered without replay or cached authentication",
    "loss of manager before start, after start or after stop preserved the pending request without a reply",
    "starting service retired, stopping service blocked admission until PID 1 confirmed idle",
    "different loaded graph denied before PAM and before retirement despite restored file",
    "graph changed and restored during password prompt and before conditional start, no unit ran",
    "staged update refused new requests, revoked rule denied without prompt, ordinary caller cannot switch policy",
    "killed revoke and restore remained unpublished until exact retry, malformed stages preserved and denied",
    "policy revoked and restored during verification, old authorization refused",
    "policy and password changes excluded during start, late account lock refused, writers available again",
    "interrupted password update kept console login, denied action and required the same new password to finish",
    "fresh authentication required, cancelled, wrong and unavailable credentials denied",
    "changes to rule, uid, password, lock, service plan or executable and disconnected peer blocked the unit",
    "stale output refused, three distinct children of PID 1 with private network and clean environment",
    "no test secret in journal or results",
    "complete",
)
LOCAL_PASSED = (
    "Linux 7.4.0 ninit",
    "single installer-format record, no shadow or password helper",
    "hidden terminal setup, confirmation and login checked",
    "terminal client verified once, wrong answer and cancellation rejected",
    "terminal client denied other uid, extra args, unsafe input and missing provider without prompting",
    "console and PAM agreed on the login password and refused an unrelated phrase",
    "replacement reached both checks, original rejected",
    "account change between PAM phases rejected",
    "rule revoked during authentication invalidated the result",
    "unsafe, malformed, missing and locked records rejected",
    "after PAM cleanup only the unchanged request passed, rule, UID, lock and password changes refused",
    "UTF-8 and 128-byte boundary, empty or oversized answer refused",
    "independent console verification after PAM disabled",
    "no test secret in journal or results",
    "complete",
)
VALIDATE_PASSED = (
    "Linux 7.4.0 ninit",
    "console account only, no action binary, session disabled",
    "NoNewPrivs, another UID, wrong password and empty input rejected",
    "sudo-rs validated the console password and account, no cached answer",
    "replacement reached sudo-rs, old and locked accounts rejected",
    "account refusal blocked validation after successful authentication",
    "PAM removed, terminal login independent, validation restored",
    "no test secret in journal or results",
    "complete",
)
SESSION_PASSED = (
    "Linux 7.4.0 ninit",
    "console record, exact sudo-rs policy, pam_unix restricted to session logging",
    "NoNewPrivs, other UID, wrong password and empty input rejected before session",
    "sudo-rs opened and closed the fixed identity probe, PATH and NX_FOREIGN checked, no cached answer",
    "account and session refusals blocked the probe at different PAM stages",
    "failed credential reinitialization stopped by the required session guard",
    "login record replaced between reinitialization and open, pending request rejected",
    "locked and replaced records rejected, new password accepted once",
    "PAM removed, independent login available, fresh authentication required after restore",
    "hidden sudo-rs terminal prompt, terminal restored, same-terminal cache denied",
    "four paired sessions, no test secret or hash in captured data",
    "complete",
)
SODIUM = Path("/nix/store/yzidbd0cj3lkfjy7v5ivipmsq7fya4c3-libsodium-1.0.22-unstable-2026-11-07/lib")
SODIUM_SHA256 = "bc460fdd1eb816df61ef02661dcc6279718efeb63a06a280c46a7669c17b7caa"


def local_probe(work, root, *, sudo, session, action=False, timing=False, menu=False):
    if timing and (action or session):
        raise ValueError("the clock only supports validation without a session or action")
    if image.sha(SODIUM / "libsodium.so.26") != SODIUM_SHA256:
        raise ValueError("wrong libsodium for the local account lab")
    lib = root / "lib/auth"
    lib.mkdir(parents=True, exist_ok=True)
    library, binary = work / "libconsole.a", work / "console-local"
    rust = [os.environ.get("RUSTC", "rustc"), "--edition", "2021", "-Dwarnings", "-O",
            "--cfg", "access_pam_lab", "--extern", f"nith_access={ROOT}/build/libnith_access.rlib",
            "-C", "panic=abort", "-C", "relocation-model=pic", "-L", f"native={SODIUM}"]
    if menu:
        rust.extend(["--cfg", "access_menu"])
    if action:
        if sudo or session:
            raise ValueError("the doas action guest does not include sudo")
        rust.extend(["--cfg", "doas_action"])
    if sudo:
        rust.extend(["--cfg", "validate_sudo"])
    if session:
        rust.extend(["--cfg", "console_sudo_session"])
    image.run(*rust, "--crate-type=staticlib", "--cfg", "pam_module", LAB / "local.rs", "-o", library)
    image.run(*rust, LAB / "local.rs", "-o", binary)
    module = lib / "pam_nx_test.so"
    image.run(os.environ.get("CC", "cc"), "-O2", "-Wall", "-Wextra", "-Werror", "-fPIC",
              *(["-DNX_VALIDATE_SUDO"] if sudo else []), *(["-DNX_TEST_SESSION"] if session else []),
              "-shared", "-Wl,-z,defs",
              "-Wl,--exclude-libs,ALL", "-I", PAM / "include",
              LAB / "pam_console.c",
              *([LAB / "timing.c", "-Wl,--wrap=nx_match,--wrap=nx_current"] if timing else []),
              library, "-L", SODIUM, "-L", PAM / "lib", "-lsodium", "-lpam",
              "-Wl,--as-needed", "-ldl", "-lm", "-lpthread", "-o", module)
    return (binary, "bin/console-local")


def unit_identity(work, *, action_clock, menu=False):
    program = work / "unit-identity"
    image.run(os.environ.get("RUSTC", "rustc"), "--edition", "2021", "-Dwarnings", "-O",
              "-C", "strip=symbols", *(["--cfg", "bench_action"] if action_clock else []),
              *(["--cfg", "access_menu"] if menu else []), LAB / "unit_identity.rs", "-o", program)
    return program


def doas_probe(work, root, proposal, *, local=False, action=False, action_clock=False, menu=False,
               managed=False, paired=False):
    if proposal.provider != "doas-rs" or proposal.rules != (
            ("deny", 1000, "demo", "root", "/bin/sh"),
            ("permit", 1000, "demo", "root", "/libexec/nixith/identity", "--uid")):
        raise ValueError("the PAM verifier accepts only its exact in-memory test policy")
    (root / "etc/nixith/access.plan").write_bytes(proposal.data)
    if local:
        (root / "etc/nixith/access.plan").chmod(0o444)
    shutil.copyfile(LAB / "ask", root / "etc/nixith/ask")
    if action and not local:
        raise ValueError("the fixed action requires the console lab")
    obj = work / "pam.o"
    peer = work / "peer.o"
    binary = work / "verdict"
    image.run(os.environ.get("CC", "cc"), "-O2", "-Wall", "-Wextra", "-Werror", "-fPIC",
              *(["-DNX_TEST_ACTION"] if action else []), *(["-DNX_TEST_SERVICE"] if managed else []),
              "-c", LAB / "peer.c", "-o", peer)
    opt = ["--cfg", "doas_action"] if action else []
    pair_args = []
    if paired:
        if not (managed and action and local) or PAIRED_LIB.is_symlink() or not PAIRED_LIB.is_file():
            raise ValueError("the managed guest needs its local build/libnx_policy.so")
        pair_args = ["--cfg", "access_paired", "-L", f"native={PAIRED_LIB.parent}",
                     "-C", f"link-arg=-Wl,-rpath,{PAIRED_LIB.parent}"]
    prefix = []
    if action:
        target = "libexec/nixith/identity"
        program = unit_identity(work, action_clock=action_clock, menu=menu)
        image.trusted_program(root, program, target, runtime="auth")
        prefix = ["env", f"NX_TEST_IDENTITY={root / target}",
                  f"NX_TEST_PERMITTED={root}/etc/nixith/access.plan",
                  f"NX_TEST_REVOKED={work}/revoked.plan",
                  f"NX_TEST_UNITS={root}/etc/nixith/services/plan"]
    programs = [(binary, "bin/verdict-probe"), (access_policy.CLIENT, "bin/doas-rs")]
    if local:
        inspector = work / "doas-rs-test"
        image.run(os.environ.get("RUSTC", "rustc"), "--edition", "2021", "-Dwarnings", "-O",
                  *opt, "--cfg", "access_console_lab", *(["--cfg", "access_service"] if managed else []),
                  "--extern", f"nith_access={ROOT}/build/libnith_access.rlib",
                  "-L", f"native={SODIUM}", "-C", f"link-arg={peer}", LAB / "terminal.rs", "-o", inspector)
        if "libpam" in image.run("patchelf", "--print-needed", inspector):
            raise ValueError("the terminal client must not link to PAM")
        programs.append((inspector, "bin/doas-rs-test"))
    image.run(os.environ.get("CC", "cc"), "-O2", "-Wall", "-Wextra", "-Werror", "-fPIC",
              *(["-DNX_TEST_LOCAL"] if local else []), *(["-DNX_TEST_SERVICE"] if managed else []),
              *(["-DNX_TEST_MENU"] if menu else []), "-I", PAM / "include", "-c", LAB / "doas.c", "-o", obj)
    image.run(*prefix, os.environ.get("RUSTC", "rustc"), "--edition", "2021", "-Dwarnings", "-O",
              *opt, *pair_args, "--cfg", "access_pam_lab", *(["--cfg", "access_console_lab"] if local else []),
              *(["--cfg", "access_menu"] if menu else []), *(["--cfg", "access_service"] if managed else []),
              "--extern", f"nith_access={ROOT}/build/libnith_access.rlib",
              "-C", f"link-arg={obj}", "-C", f"link-arg={peer}",
              "-C", f"link-arg=-L{PAM}/lib", "-C", f"link-arg=-Wl,-rpath,{PAM}/lib",
              "-C", "link-arg=-lpam", LAB / "doas.rs", "-o", binary)
    return programs


def restricted_rule(proposal):
    # No interpolation of account, path or arguments into the sudoers language.
    if proposal.provider != "sudo-rs" or proposal.rules != (
            ("permit", 1000, "demo", "root", "/libexec/nixith/identity", "--uid"),):
        raise ValueError("the RAM lab accepts only the fixed identity probe")
    return ('Defaults secure_path="/bin"\nDefaults timestamp_timeout=0\n'
            'Defaults passwd_tries=1\nDefaults !pwfeedback\n'
            'demo ALL=(root) PASSWD: /libexec/nixith/identity --uid\n')


def prepare_tree(work, args, *, timing=False, action_clock=False, menu=False, service_clock=False):
    managed = getattr(args, "doas_service", False)
    paired = getattr(args, "paired", False) or (managed and menu)
    if service_clock and (not managed or timing or action_clock or menu):
        raise ValueError("the managed benchmark needs an isolated service guest")
    if paired and not managed:
        raise ValueError("the paired verifier requires the managed doas guest")
    if managed and (timing or action_clock or args.policy != SERVICE_POLICY or args.sudo_session
                    or args.sudo_validate or not (args.console and args.doas and args.local and args.doas_action)):
        raise ValueError("the managed verifier requires its dedicated configuration")
    if action_clock or menu:
        doas_policy = SERVICE_POLICY if menu else ACTION_POLICY
        policy = doas_policy if args.doas else ROOT / "configs/console/access-sudo.nith"
        features = (args.doas, args.local, args.doas_action, args.sudo_session)
        if (timing or (action_clock and menu) or (menu and managed != args.doas)
                or not args.console or args.sudo_validate or
                features not in ((True, True, True, False), (False, False, False, True)) or args.policy != policy):
            raise ValueError("this guest requires exactly one fixed identity configuration")
    if timing and (not args.console or args.doas_action or args.sudo_session or
                   (args.doas, args.local, args.sudo_validate) not in ((True, True, False), (False, False, True))):
        raise ValueError("timing requires one validation-only PAM configuration")
    root = work / "root"
    for folder in ("bin", "etc/pam.d", "etc/nixith", "dev", "proc", "sys", "run", "tmp",
                   "home/demo", "var/log", "root", "libexec/nixith"):
        (root / folder).mkdir(exist_ok=True, parents=True)
    (root / "root").chmod(0o700)
    (root / "var/run").symlink_to("/run")
    unix_session = not args.console or args.sudo_session
    for path, digest in PINS.items():
        if ((args.doas and path == SUDO) or (args.console and path.name == "unix_chkpwd")
                or (not unix_session and path.name in ("pam_unix.so", "libcrypt.so.2"))):
            continue
        if image.sha(path) != digest:
            raise ValueError(f"unverified lab component: {path.name}")
    project = None
    if args.doas_action or (not args.doas and args.policy == access_project.SUDO_POLICY):
        if args.doas_action and args.policy != (SERVICE_POLICY if managed else ACTION_POLICY):
            raise ValueError("the diagnostic requires its dedicated configuration")
        project = access_project.prepare(work, args.policy, args.nith, args.ninit, args.engine,
                                         alternate=args.doas_action and not managed)
        proposal = project.proposal
    else:
        # A validation-only test must never inherit an action from its policy source.
        proposal = access_policy.compile_policy(args.policy, args.nith, args.engine)
    if args.local:
        access_policy.check_confirmation(args.engine)
    if not args.doas:
        (root / "etc/sudoers-rs").write_text(restricted_rule(proposal))
        (root / "etc/sudoers-rs").chmod(0o440)
    for name in ("passwd", "group"):
        if project is None:
            shutil.copyfile(ROOT / "configs/console/etc" / name, root / "etc" / name)
        else:
            (root / "etc" / name).write_bytes(project.accounts[name])
    if args.doas or args.console:
        with (root / "etc/passwd").open("a") as out:
            out.write("visitor:x:1001:1000:Visitor:/:/bin/false\n")
    (root / "etc/nsswitch.conf").write_text("passwd: files\ngroup: files\nshadow: files\nhosts: files\n")
    (root / "etc/hosts").write_text("127.0.0.1 localhost access-test\n")
    if args.console:
        service = "nx-doas" if args.doas else "sudo"
        session = "pam_unix" if args.sudo_session else "pam_deny"
        guard = "session requisite /lib/auth/pam_nx_test.so\n" if args.sudo_session else ""
        (root / "etc/pam.d" / service).write_text(
            "auth required /lib/auth/pam_nx_test.so\naccount required /lib/auth/pam_nx_test.so\n"
            f"{guard}session required /lib/auth/{session}.so\npassword required /lib/auth/pam_deny.so\n")
    else:
        # Locked placeholders. The guest creates a disposable account secret in RAM.
        (root / "etc/shadow").write_text("root:!:19000:0:99999:7:::\ndemo:!:19000:0:99999:7:::\n")
        (root / "etc/shadow").chmod(0o600)
        for name in ("nx-doas" if args.doas else "sudo", "nx-test"):
            (root / "etc/pam.d" / name).write_text(
                "auth required /lib/auth/pam_unix.so\naccount required /lib/auth/pam_unix.so\n"
                "session required /lib/auth/pam_unix.so\npassword required /lib/auth/pam_deny.so\n")
    (root / "etc/pam.d/other").write_text("".join(
        f"{step} required /lib/auth/pam_deny.so\n" for step in ("auth", "account", "session", "password")))
    if "statically linked" not in image.run("file", "-L", args.busybox):
        raise ValueError("static BusyBox required")
    doas_script = "check-local" if args.local else "check-doas"
    if args.doas:
        if managed:
            doas_script = "check-service"
        elif args.doas_action:
            doas_script = "check-action"
            for name in ("interrupt-action", "revision-action", "update-action"):
                shutil.copyfile(LAB / name, root / "etc/nixith" / name)
        scripts = [(LAB / doas_script, "bin/check-access")]
    elif args.sudo_validate:
        scripts = [(LAB / "check-validate", "bin/check-access")]
    else:
        script = "check-session" if args.sudo_session else "check-access"
        scripts = [(LAB / script, "bin/check-access"), (LAB / "run-user", "bin/run-user")]
    if args.console:
        shutil.copyfile(LAB / "console-input", root / "etc/nixith/console-input")
    for source, dest in ((args.busybox, "bin/busybox"), (LAB / "init", "init"),
                         *scripts, (ROOT / "boot/final", "bin/final")):
        shutil.copyfile(source, root / dest)
        (root / dest).chmod(0o755)
    for name in ("sh", "false", "true"):
        (root / "bin" / name).symlink_to("busybox")
    (root / "bin/ninitctl").symlink_to("ninit")
    services = root / "etc/nixith/services"
    if project is None:
        image.run(args.nith, "compile", LAB / "lab.nith", services)
        if image.sha(services / "plan") != access_project.CONTROLLER_PLAN:
            raise ValueError("validation requires only the test controller")
    else:
        project.services.rename(services)
        if project.alternate is not None:
            (root / "etc/nixith/alternate").write_bytes(project.alternate)
    image.run(args.ninit, "--check", services)
    probe = work / "probe"
    identity = work / "identity"
    if args.console:
        login = [local_probe(work, root, sudo=not args.doas, session=args.sudo_session,
                             action=args.doas_action, timing=timing, menu=menu)]
    else:
        image.run(os.environ.get("CC", "cc"), "-O2", "-Wall", "-Wextra", "-Werror", LAB / "login.c",
                  "-I", PAM / "include", "-L", PAM / "lib", "-Wl,-rpath," + str(PAM / "lib"),
                  "-lpam", "-o", probe)
        login = [(PAM / "sbin/unix_chkpwd", "libexec/nixith/unix_chkpwd"), (probe, "bin/login-probe")]
    if args.doas:
        programs = doas_probe(work, root, proposal, local=args.local, action=args.doas_action,
                               action_clock=action_clock or service_clock, menu=menu, managed=managed, paired=paired)
    elif args.sudo_validate:
        programs = [(SUDO, "bin/sudo")]
    else:
        if action_clock:
            identity = unit_identity(work, action_clock=True)
        else:
            image.run(os.environ.get("RUSTC", "rustc"), "--edition", "2021", "-Dwarnings", "-O",
                      LAB / "identity.rs", "-o", identity)
        programs = [(identity, "libexec/nixith/identity"), (SUDO, "bin/sudo")]
    for binary, dest in ((args.ninit, "bin/ninit"), *programs, *login):
        image.trusted_program(root, binary, dest, runtime="auth")
    libs = root / "lib/auth"
    witness = libs / PAIRED_LIB.name
    if witness.exists() != paired or (paired and image.sha(witness) != image.sha(PAIRED_LIB)):
        raise ValueError("unexpected in-process Rattle dependency")
    if image.sha(libs / "libpam.so.0") != PINS[PAM / "lib/libpam.so.0"]:
        raise ValueError("PAM link mismatch")
    if args.console and image.sha(libs / "libsodium.so.26") != SODIUM_SHA256:
        raise ValueError("libsodium link mismatch")
    if args.sudo_session and not (libs / "libcrypt.so.2").exists():
        shutil.copyfile(CRYPT, libs / "libcrypt.so.2")
    if unix_session and image.sha(libs / "libcrypt.so.2") != PINS[CRYPT]:
        raise ValueError("libcrypt link mismatch")
    for library in (("pam_unix", "pam_deny") if unix_session else ("pam_deny",)):
        filename = library + ".so"
        shutil.copyfile(PAM / "lib/security" / filename, libs / filename)
    for lib in libs.iterdir():
        if image.run("patchelf", "--print-rpath", lib).strip():
            image.run("patchelf", "--remove-rpath", lib)
    if args.console:
        required = image.run("patchelf", "--print-needed", libs / "pam_nx_test.so").splitlines()
        missing = [name for name in required if not (libs / name).is_file()]
        if missing:
            raise ValueError(f"unavailable guest PAM dependencies: {missing}")
    if args.doas:
        if ((root / "libexec/nixith/identity").exists() != args.doas_action
                or (b"nx-identity\0" in (root / "etc/nixith/services/plan").read_bytes()) != args.doas_action
                or (b"NX-UNIT unavailable" in (root / "bin/verdict-probe").read_bytes()) != args.doas_action
                or (b"NX-PAIRED 544 ok pid=" in (root / "bin/verdict-probe").read_bytes()) != paired
                or (b"NX-SERVICE ready pid=" in (root / "bin/verdict-probe").read_bytes()) != managed
                or (b"nx-verifier\0" in (root / "etc/nixith/services/plan").read_bytes()) != managed
                or (args.local and (b"run-self" in (root / "bin/doas-rs-test").read_bytes()) != args.doas_action)
                or b"run-self" in (root / "bin/doas-rs").read_bytes()):
            raise ValueError("unexpected action capability in the doas lab")
    if any(entry.lstat().st_mode & 0o6000 for entry in root.rglob("*")):
        raise ValueError("unexpected set-ID file on the build host")
    return root


def populate(work, args):
    root = prepare_tree(work, args)
    archive = work / "lab.cpio"
    image.cpio(root, archive)
    return archive


def exercise(args):
    with tempfile.TemporaryDirectory(prefix="access-guest-") as directory:
        work = Path(directory)
        initrd = populate(work, args)
        print("Booting a disposable RAM guest, Linux 7.4.0, ninit, no network or disk", flush=True)
        serial = ram_lab.launch(work, args.kernel, initrd, lab="access", tcg=args.tcg)
        lines = serial.decode("utf-8", "replace").splitlines()
        markers = [line.removeprefix("ACCESS-LAB ") for line in lines if line.startswith("ACCESS-LAB ")]
        if args.doas_service:
            expected = (SERVICE_PASSED[:-1] + (PAIRED_PASSED, "complete") if args.paired else SERVICE_PASSED)
            events = [line for line in lines if line.startswith(("NX-IDENTITY-", "NX-RUN "))]
            required = []
            for label in ("first", "second", "incomplete", "interrupted", "restored", "cancelled", "manual"):
                required.extend(["NX-RUN " + label, "NX-IDENTITY-ENTERED"])
                if label == "incomplete":
                    required.append("NX-IDENTITY-OMIT")
                required.append("NX-RUN end")
            if (events != required or b"$argon2" in serial or b"panicked at " in serial
                    or lines.count("NIXITH-SHUTDOWN") != 1):
                markers.append("wrong service trace")
        elif args.doas_action:
            expected = ACTION_PASSED
            events = [line for line in lines if line.startswith(("NX-IDENTITY-", "NX-RUN "))]
            if events != [
                    "NX-RUN terminal", "NX-IDENTITY-ENTERED", "NX-RUN end",
                    "NX-RUN incomplete", "NX-IDENTITY-ENTERED", "NX-IDENTITY-OMIT", "NX-RUN end",
                    "NX-RUN pending", "NX-RUN end",
                    "NX-RUN started", "NX-IDENTITY-ENTERED", "NX-RUN end",
                    "NX-RUN stopped", "NX-IDENTITY-ENTERED", "NX-RUN end",
                    "NX-RUN missing-before-start", "NX-RUN end",
                    "NX-RUN missing-after-start", "NX-IDENTITY-ENTERED", "NX-RUN end",
                    "NX-RUN missing-after-stop", "NX-IDENTITY-ENTERED", "NX-RUN end",
                    "NX-RUN starting", "NX-IDENTITY-ENTERED", "NX-IDENTITY-HELD", "NX-RUN end",
                    "NX-RUN stopping", "NX-IDENTITY-ENTERED", "NX-IDENTITY-HELD", "NX-RUN end",
                    "NX-RUN released", "NX-IDENTITY-ENTERED", "NX-RUN end",
                    "NX-RUN final", "NX-IDENTITY-ENTERED", "NX-RUN end"]:
                markers.append("wrong order or number of diagnostic invocations")
        elif args.sudo_session:
            expected = SESSION_PASSED
        elif args.sudo_validate:
            expected = VALIDATE_PASSED
        elif args.local:
            expected = LOCAL_PASSED
        else:
            expected = DOAS_PASSED if args.doas else PASSED
        failures = [line for line in lines if line.startswith("ninit: ") and line.endswith(" failed")]
        expected_failures = ["ninit: nx-verifier failed"] * 3 if args.doas_service else []
        if (markers != list(expected) or "NIXITH-SHUTDOWN" not in lines or failures != expected_failures):
            if args.doas_service:
                print(f"manager reported {len(failures)} failures, expected three verifier interruptions", file=sys.stderr)
            for line in markers[-18:]:
                print("".join(ch for ch in line if ch.isprintable())[:240], file=sys.stderr)
            raise SystemExit("authentication lab failed")
        for marker in markers[:-1]:
            print("PASS", marker)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--engine", type=Path, default=access_policy.ORACLE)
    parser.add_argument("--policy", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--sudo-session", action="store_true", help="test one sudo-rs action with a console account")
    group.add_argument("--sudo-validate", action="store_true", help="test sudo-rs -v with a console account only")
    group.add_argument("--doas-action", action="store_true", help="test one fixed Nith oneshot with the console account")
    group.add_argument("--doas-service", action="store_true", help="test a ninit-owned verifier, socket and restart budget")
    group.add_argument("--doas", action="store_true", help="test the doas policy with PAM, no execution")
    group.add_argument("--local", action="store_true", help="share a temporary console password record with PAM")
    parser.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    parser.add_argument("--kernel", type=Path, default=image.kernel)
    parser.add_argument("--paired", action="store_true", help="check the Rattle library in the managed doas guest")
    parser.add_argument("--tcg", action="store_true")
    options = parser.parse_args()
    if options.paired and not options.doas_service:
        parser.error("--paired requires --doas-service")
    options.doas_action = options.doas_action or options.doas_service
    options.local = options.local or options.doas_action
    options.console = options.local or options.sudo_validate or options.sudo_session
    options.doas = options.doas or options.local
    if options.doas_action and options.policy is not None:
        parser.error("the diagnostic uses only its bundled Nith configuration")
    if options.doas_service:
        options.policy = SERVICE_POLICY
    if options.policy is None:
        options.policy = ROOT / "configs/console" / ("access-pam.nith" if options.doas else "access-sudo.nith")
    if not os.getuid() or not os.geteuid():
        parser.error("run as an ordinary build user")
    if not options.busybox or not options.busybox.is_file():
        parser.error("set BUSYBOX or pass --busybox with a static executable")
    os.umask(0o022)
    exercise(options)
