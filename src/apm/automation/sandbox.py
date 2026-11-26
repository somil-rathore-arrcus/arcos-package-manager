"""A local, offline sandbox that exercises the whole pipeline with real git.

`apm automation sandbox` builds, under out/automation/sandbox/ by default:

  repos/linux-stable.git     upstream "linux-6.1.y": Linux 6.1.55 .. 6.1.57
  repos/arrcus-linux.git     the fork: RT3 (6.1.55 + ARCoS commits) and
                             ST7 (6.1.56 + ARCoS commits)
  repos/iproute2.git         a package upstream
  repos/arrcus-iproute2.git  its fork, branch RT3
  tracks.sandbox.yaml        a config pointing at those repositories, with
                             every integration on its mock

The history is built so that every analysis outcome appears at least once:
CVE fixes, Cc: stable, Fixes:, ignored paths, a release marker, a revert of a
security fix, a patch-id duplicate (ST7 already carries a fix under another
SHA), a referenced backport (RT3 names one in "cherry picked from"), and a
conflict (RT3 changed the same lines as an upstream fix). Nothing here
touches a network or a real repository.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from typing import Dict, Optional

import yaml

from ..config import ROOT

DEFAULT_DIR = ROOT / "out" / "automation" / "sandbox"
AUTHOR = ("Upstream Maintainer", "maintainer@example.invalid")
ARCOS = ("ARCoS Engineer", "engineer@example.invalid")


def _git(cwd: Path, *args: str, author=AUTHOR, date: Optional[str] = None) -> str:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(cwd), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1],
        "GIT_COMMITTER_NAME": author[0], "GIT_COMMITTER_EMAIL": author[1],
    }
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


class _Repo:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.day = 0
        path.mkdir(parents=True, exist_ok=True)
        _git(path, "init", "-q", "-b", "main", ".")

    def write(self, name: str, content: str) -> None:
        target = self.path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    def edit(self, name: str, old: str, new: str) -> None:
        text = (self.path / name).read_text()
        if old not in text:
            raise RuntimeError(f"sandbox fixture: {old!r} not in {name}")
        self.write(name, text.replace(old, new, 1))

    def commit(self, subject: str, body: str = "", author=AUTHOR) -> str:
        self.day += 1
        _git(self.path, "add", "-A")
        message = f"{subject}\n\n{body}".strip() + "\n"
        _git(self.path, "commit", "-q", "-m", message, author=author,
             date=f"2026-10-{min(self.day, 28):02d}T10:00:00+00:00")
        return _git(self.path, "rev-parse", "HEAD")

    def branch(self, name: str, at: str) -> None:
        _git(self.path, "checkout", "-q", "-B", name, at)

    def publish(self, bare: Path, *branches: str) -> None:
        if not bare.exists():
            _git(bare.parent, "init", "-q", "--bare", bare.name)
        for branch in branches:
            _git(self.path, "push", "-q", "--force", str(bare), f"{branch}:refs/heads/{branch}")


def _makefile(sublevel: int) -> str:
    return (f"# SPDX-License-Identifier: GPL-2.0\nVERSION = 6\nPATCHLEVEL = 1\n"
            f"SUBLEVEL = {sublevel}\nEXTRAVERSION =\nNAME = Curry Ramen\n")


BASE_FILES = {
    "net/ipv4/tcp.c": [
        "/* tcp.c - sandbox fixture */", "void tcp_close(struct sock *sk, long timeout)",
        "{", "\tlock_sock(sk);", "\t__tcp_close(sk, timeout);", "\trelease_sock(sk);",
        "\tsock_put(sk);", "}"],
    "net/bridge/br_fdb.c": [
        "/* br_fdb.c - sandbox fixture */", "static unsigned long br_fdb_ageing = 300;",
        "static int br_fdb_age(const struct net_bridge_fdb_entry *f)", "{",
        "\treturn jiffies - f->updated;", "}"],
    "net/netfilter/nf_tables_api.c": [
        "/* nf_tables_api.c - sandbox fixture */", "static void nft_set_elem_remove(struct nft_set *set)",
        "{", "\tnft_set_elem_destroy(set);", "}"],
    "fs/ext4/inode.c": [
        "/* inode.c - sandbox fixture */", "static int ext4_check_bitmap(int bit, int max)",
        "{", "\treturn bit <= max;", "}"],
    "mm/memory.c": [
        "/* memory.c - sandbox fixture */", "static vm_fault_t do_wp_page(struct vm_fault *vmf)",
        "{", "\tstruct page *page = vmf->page;", "\treturn wp_page_copy(vmf, page);", "}"],
    "drivers/gpu/drm/amd/amdgpu/amdgpu_drv.c": [
        "/* amdgpu_drv.c - sandbox fixture */", "static int amdgpu_flicker_fix = 0;"],
    "drivers/net/ethernet/intel/igb/igb_main.c": [
        "/* igb_main.c - sandbox fixture */", "static int igb_probe(struct pci_dev *pdev)", "{",
        "\tstruct igb_adapter *adapter = alloc(sizeof(*adapter));",
        "\tif (igb_sw_init(adapter))", "\t\treturn -ENOMEM;", "\treturn 0;", "}"],
    "net/ipv4/fib_trie.c": [
        "/* fib_trie.c - sandbox fixture */", "static int fib_lookup_checked(int idx, int max)",
        "{", "\treturn idx < max ? idx : -EINVAL;", "}"],
    "Documentation/networking/bridge.rst": ["Bridge", "======", "", "The bridge ageing tiem is 300s."],
}


def _stable_body(text: str, mainline: str, extra: str = "") -> str:
    return (f"commit {mainline} upstream.\n\n{text}\n\n{extra}"
            "Signed-off-by: Upstream Maintainer <maintainer@example.invalid>\n"
            "Signed-off-by: Greg Kroah-Hartman <gregkh@example.invalid>")


def build(root: Path = DEFAULT_DIR, reset: bool = False) -> Path:
    """Create the sandbox (or reuse it) and return the config file's path."""
    root = Path(root)
    config_file = root / "tracks.sandbox.yaml"
    if reset and root.exists():
        shutil.rmtree(root)
    if config_file.is_file():
        return config_file
    repos = root / "repos"
    work = root / "work"
    repos.mkdir(parents=True, exist_ok=True)
    shas = _kernel(work / "linux", repos)
    _package(work / "iproute2", repos)
    shutil.rmtree(work, ignore_errors=True)
    config_file.write_text(_config(root, repos))
    (root / "fixture-shas.yaml").write_text(yaml.safe_dump(shas, sort_keys=False))
    return config_file


def _kernel(path: Path, repos: Path) -> Dict[str, str]:
    up = _Repo(path)
    up.write("Makefile", _makefile(55))
    for name, lines in BASE_FILES.items():
        up.write(name, "\n".join(lines) + "\n")
    shas: Dict[str, str] = {"v6.1.55": up.commit("Linux 6.1.55")}
    def m(n: int) -> str:  # deterministic stand-ins for mainline SHAs
        return hashlib.sha1(f"sandbox-mainline-{n}".encode()).hexdigest()

    up.edit("net/netfilter/nf_tables_api.c", "\tnft_set_elem_destroy(set);",
            "\tif (!set)\n\t\treturn;\n\tnft_set_elem_destroy(set);\n\tset->ops = NULL;")
    shas["nf_tables_uaf"] = up.commit(
        "netfilter: nf_tables: fix use-after-free in set element removal",
        _stable_body("A removed element could be freed twice. This is CVE-2026-31001.",
                     m(0xA1), "Fixes: 0123456789ab (\"netfilter: nf_tables: add set removal\")\n"
                     "Cc: stable@vger.kernel.org\n"))
    up.edit("fs/ext4/inode.c", "\treturn bit <= max;", "\treturn bit < max;")
    shas["ext4_bitmap"] = up.commit(
        "ext4: fix off-by-one in inode bitmap check",
        _stable_body("The last bit was accepted although it is out of range.", m(0xA2),
                     "Cc: stable@vger.kernel.org\n"))
    up.edit("Documentation/networking/bridge.rst", "tiem", "time")
    shas["doc_typo"] = up.commit("Documentation: bridge: fix typo",
                                 _stable_body("Spelling.", m(0xA3)))
    up.write("Makefile", _makefile(56))
    shas["v6.1.56"] = up.commit("Linux 6.1.56")

    up.edit("net/bridge/br_fdb.c", "static unsigned long br_fdb_ageing = 300;",
            "static unsigned long br_fdb_ageing = 300UL; /* seconds, overflow-safe */")
    shas["br_fdb_overflow"] = up.commit(
        "net: bridge: fix FDB ageing overflow",
        _stable_body("The ageing time overflowed on 32-bit hosts.", m(0xA5),
                     "Fixes: 89abcdef0123 (\"net: bridge: ageing\")\nCc: stable@vger.kernel.org\n"))
    up.edit("net/ipv4/tcp.c", "\trelease_sock(sk);\n\tsock_put(sk);",
            "\trelease_sock(sk);\n\tif (refcount_read(&sk->sk_refcnt))\n\t\tsock_put(sk);")
    shas["tcp_close_uaf"] = up.commit(
        "tcp: fix race in tcp_close() leading to use-after-free",
        _stable_body("Fixes CVE-2026-31002.", m(0xA6), "Cc: stable@vger.kernel.org\n"))
    up.edit("drivers/gpu/drm/amd/amdgpu/amdgpu_drv.c", "= 0;", "= 1;")
    shas["amdgpu_flicker"] = up.commit(
        "drm/amdgpu: fix display flicker on resume",
        _stable_body("Flicker after resume.", m(0xA7), "Cc: stable@vger.kernel.org\n"))
    up.edit("mm/memory.c", "\tstruct page *page = vmf->page;",
            "\tstruct page *page = vmf->page;\n\tif (!page)\n\t\treturn VM_FAULT_OOM;")
    shas["mm_wp_null"] = up.commit(
        "mm: fix NULL dereference in do_wp_page()",
        _stable_body("A NULL page was dereferenced.", m(0xA8),
                     "Fixes: fedcba987654 (\"mm: wp page copy\")\n"))
    up.edit("drivers/net/ethernet/intel/igb/igb_main.c", "\tif (igb_sw_init(adapter))\n\t\treturn -ENOMEM;",
            "\tif (igb_sw_init(adapter)) {\n\t\tfree(adapter);\n\t\treturn -ENOMEM;\n\t}")
    shas["igb_leak"] = up.commit(
        "igb: fix memory leak on probe failure",
        _stable_body("adapter leaked when igb_sw_init failed.", m(0xA9),
                     "Fixes: 0a1b2c3d4e5f (\"igb: probe\")\nCc: stable@vger.kernel.org\n"))
    up.edit("net/ipv4/fib_trie.c", "\treturn idx < max ? idx : -EINVAL;",
            "\treturn idx <= max ? idx : -EINVAL;")
    shas["revert_fib"] = up.commit(
        'Revert "ipv4: fib: fix CVE-2026-29999 out-of-bounds lookup"',
        _stable_body("This reverts the fix for CVE-2026-29999; it broke route lookups.", m(0xAA)))
    up.write("Makefile", _makefile(57))
    shas["v6.1.57"] = up.commit("Linux 6.1.57")
    up.branch("linux-6.1.y", "main")
    up.publish(repos / "linux-stable.git", "linux-6.1.y")

    # RT3: 6.1.55 plus ARCoS commits, one of which changes the line the
    # bridge fix changes (conflict), and one backports the mm fix by hand.
    up.branch("RT3", shas["v6.1.55"])
    up.edit("net/bridge/br_fdb.c", "static unsigned long br_fdb_ageing = 300;",
            "static unsigned long br_fdb_ageing = 600; /* ARCoS: longer ageing for routers */")
    up.commit("arcos: bridge: longer FDB ageing for ARCoS routers", author=ARCOS)
    up.write("arch/x86/configs/arcos_defconfig", "CONFIG_PREEMPT_VOLUNTARY=y\nCONFIG_BRIDGE=y\n")
    up.commit("arcos: add ARCoS kernel config", author=ARCOS)
    up.edit("mm/memory.c", "\tstruct page *page = vmf->page;",
            "\tstruct page *page = vmf->page;\n\t/* ARCoS backport */\n\tif (!page)\n\t\treturn VM_FAULT_OOM;")
    up.commit("mm: fix NULL dereference in do_wp_page()",
              f"Backported by hand for RT3.\n\n(cherry picked from commit {shas['mm_wp_null']})",
              author=ARCOS)

    # ST7: 6.1.56 plus ARCoS commits, one of which is the tcp fix applied by
    # hand under another SHA (same diff - patch-id finds it).
    up.branch("ST7", shas["v6.1.56"])
    up.write("arch/x86/configs/arcos_defconfig", "CONFIG_PREEMPT_DYNAMIC=y\nCONFIG_BRIDGE=y\n")
    up.commit("arcos: ST7 platform defaults", author=ARCOS)
    up.edit("net/ipv4/tcp.c", "\trelease_sock(sk);\n\tsock_put(sk);",
            "\trelease_sock(sk);\n\tif (refcount_read(&sk->sk_refcnt))\n\t\tsock_put(sk);")
    up.commit("tcp: close race in tcp_close (ARCoS early backport)",
              "Taken early for ST7 before it reached stable.", author=ARCOS)
    up.publish(repos / "arrcus-linux.git", "RT3", "ST7")
    return shas


def _package(path: Path, repos: Path) -> None:
    up = _Repo(path)
    up.write("ip/ipaddress.c", "static char buf[64];\nvoid print_addr(const char *s)\n{\n"
                               "\tstrcpy(buf, s);\n}\n")
    up.write("tc/tc.c", "int main(void)\n{\n\tprintf(\"tc\");\n\treturn 0;\n}\n")
    base = up.commit("v6.1.0")
    up.edit("ip/ipaddress.c", "\tstrcpy(buf, s);", "\tsnprintf(buf, sizeof(buf), \"%s\", s);")
    up.commit("ip: fix buffer overflow when printing long addresses",
              "Fixes CVE-2026-31010.\n\nSigned-off-by: Upstream Maintainer <maintainer@example.invalid>")
    up.edit("tc/tc.c", "printf(\"tc\");", "printf(\"tc\\n\");")
    up.commit("tc: print a trailing newline")
    up.branch("main", "main")
    up.publish(repos / "iproute2.git", "main")
    up.branch("RT3", base)
    up.write("debian/changelog", "iproute2 (6.1.0-1arcos1) bookworm; urgency=medium\n\n"
                                 "  * ARCoS build.\n\n -- ARCoS Engineer <engineer@example.invalid>"
                                 "  Mon, 05 Oct 2026 10:00:00 +0000\n")
    up.commit("debian: ARCoS packaging", author=ARCOS)
    up.publish(repos / "arrcus-iproute2.git", "RT3")


def _config(root: Path, repos: Path) -> str:
    url = lambda name: str(repos / name)  # noqa: E731
    config = {
        "version": 1,
        "integrations": {
            "git": {"mode": "local", "push": False},
            "builder": {"provider": "mock"},
            "tests": {"provider": "mock"},
            "pull_requests": {"provider": "mock", "enabled": False},
            "notifications": {"mock": {"enabled": True}, "slack": {"enabled": False},
                              "email": {"enabled": False}},
        },
        "access": {"users": {
            "operator@example.invalid": ["operator"],
            "rt3-approver@example.invalid": ["approver"],
            "st7-approver@example.invalid": ["approver"],
            "qa@example.invalid": ["qa"],
            "viewer@example.invalid": ["viewer"],
        }},
        "defaults": {
            "monitoring": {"interval_minutes": 60, "max_commits_per_run": 500},
            "update_policy": {"relevance": {"ignore_paths": [
                "Documentation/", "drivers/gpu/", "sound/"]}},
            "build": {"timeout_minutes": 30, "poll_seconds": 2, "max_retries": 1,
                      "parameters": {"BRANCH": "{working_branch}", "DEBIAN_RELEASE": "bookworm",
                                     "TARGETS": "sa"},
                      "artifact_path_template": "/nfs1/newdaily/{working_branch}/"},
            "notifications": {"email": ["kernel-team@example.invalid"],
                              "slack_channel": "#apm-sandbox"},
        },
        "tracks": {
            "rt3": {
                "name": "RT3", "release_label": "R8.7.1A (sandbox)",
                "description": "Sandbox copy of the RT3 release train: security fixes only.",
                "components": [
                    {"name": "linux", "kind": "kernel", "repository": url("arrcus-linux.git"),
                     "protected_branch": "RT3", "upstream_repository": url("linux-stable.git"),
                     "upstream_branch": "linux-6.1.y"},
                    {"name": "iproute2", "kind": "package",
                     "repository": url("arrcus-iproute2.git"), "protected_branch": "RT3",
                     "upstream_repository": url("iproute2.git"), "upstream_branch": "main"},
                ],
                "update_policy": {"mode": "security", "min_priority": "HIGH",
                                  "on_conflict": "park"},
                "build": {"job": "RT3_ARCOS_BUILDER",
                          "mock": {"outcomes": ["SUCCESS"], "duration_seconds": 8}},
                "owners": {"approvers": ["rt3-approver@example.invalid"],
                           "qa": ["qa@example.invalid"],
                           "operators": ["operator@example.invalid"],
                           "resolvers": ["engineer@example.invalid"]},
                "pull_request": {"jira_key": "ANPN-0000"},
                "todo": ["Sandbox: every repository is local; builds, tests and PRs are mocks."],
            },
            "st7": {
                "name": "ST7", "release_label": "S train 7 (sandbox)",
                "description": "Sandbox copy of the ST7 release train: stable catch-up.",
                "components": [
                    {"name": "linux", "kind": "kernel", "repository": url("arrcus-linux.git"),
                     "protected_branch": "ST7", "upstream_repository": url("linux-stable.git"),
                     "upstream_branch": "linux-6.1.y"},
                ],
                "update_policy": {"mode": "catch-up", "on_conflict": "park"},
                "build": {"job": "ST7_ARCOS_BUILDER",
                          "mock": {"outcomes": ["FAILURE", "SUCCESS"], "duration_seconds": 8}},
                "tests": {"stages": [
                    {"name": "build_validation", "runner": "builtin"},
                    {"name": "package_validation", "runner": "builtin"},
                    {"name": "kernel_validation", "runner": "builtin"},
                    {"name": "unit_tests", "runner": "mock"},
                    {"name": "integration_tests", "runner": "mock"},
                    {"name": "sanity_tests", "runner": "mock", "required": False,
                     "mock_outcome": "FAILED", "owner": "sit-team@example.invalid"},
                    {"name": "qa_validation", "runner": "manual", "owner": "qa@example.invalid"},
                ]},
                "owners": {"approvers": ["st7-approver@example.invalid"],
                           "qa": ["qa@example.invalid"],
                           "operators": ["operator@example.invalid"]},
                "pull_request": {"jira_key": "ANPN-0001"},
                "todo": ["Sandbox: the first mock build fails on purpose to show retry."],
            },
        },
    }
    header = ("# Generated by `apm automation sandbox`. Local repositories and mock\n"
              "# integrations only; safe to delete (out/ is not committed).\n")
    return header + yaml.safe_dump(config, sort_keys=False)
