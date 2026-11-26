"""Command line entry point: discover, resolve, report."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .cache import HttpCache
from .config import (
    ROOT, Environment, load_overrides, load_packages, load_settings,
    packages_file,
)
from .discovery.catalog import build_catalog, write_catalog
from .discovery.gitmodules import discover
from .report import write_csv, write_xlsx

log = logging.getLogger("apm")


def _context():
    settings = load_settings()
    env = Environment.from_env()
    cache = HttpCache(env.cache_dir / "http", env.cache_ttl, env.http_timeout)
    transports = env.transports(settings)
    return settings, env, cache, transports


def cmd_discover(args) -> int:
    settings, _, _, transports = _context()
    per_release = discover(transports, settings)
    catalog = build_catalog(per_release, settings)
    target = packages_file()
    write_catalog(catalog, target, settings)
    packages = catalog["packages"]
    if args.json:
        # The discovery result itself, for anything that wants the package set
        # without parsing YAML. The count is whatever the manifest holds.
        discovered = [
            {
                "package": name,
                "repository": entry.get("github_repository", ""),
                "path": entry.get("submodule_path", ""),
                "releases": entry.get("releases", []),
                "branches": entry.get("branches", {}),
            }
            for name, entry in sorted(packages.items())
            if not args.release or args.release in entry.get("releases", [])
        ]
        print(json.dumps(discovered, indent=2))
        return 0
    print(f"discovered {len(packages)} packages -> {target}")
    for release in settings.release_ids:
        count = sum(1 for p in packages.values() if release in p["releases"])
        print(f"  {release}: {count}")
    return 0


def cmd_resolve_release(args) -> int:
    """Discover + resolve one release, and write its report. See resolve_bookworm."""
    from .resolve_bookworm import run as run_release

    return run_release(
        release=args.release,
        out_dir=Path(args.out_dir),
        rediscover=not args.no_discover,
        ancestry_enabled=not args.no_ancestry,
        packages_wanted=args.package,
    )


def cmd_generate_upstream_md(args) -> int:
    from .generate_upstream_md import run as run_md

    return run_md(
        release=args.release,
        branch=args.branch,
        out_dir=Path(args.out_dir),
        packages_wanted=args.package,
        include_needs_review=args.include_needs_review,
        read_remote=not args.offline,
    )


def cmd_publish_upstream_md(args) -> int:
    from .publish_upstream_md import run_from_args

    return run_from_args(args)


def cmd_upstream_md_report(args) -> int:
    from .publishing_report import run as run_report

    return run_report(Path(args.out_dir), check=args.verify)


def cmd_resolve(args) -> int:
    settings, env, cache, transports = _context()
    packages = load_packages()
    if not packages:
        print("no packages; run `discover` first", file=sys.stderr)
        return 1
    if args.package:
        wanted = set(args.package)
        packages = [p for p in packages if p.name in wanted]
        missing = wanted - {p.name for p in packages}
        if missing:
            print(f"unknown package(s): {', '.join(sorted(missing))}", file=sys.stderr)
            return 1

    from .services.container import build_resolver

    resolver = build_resolver(
        env, settings, transports, cache, ancestry_enabled=not args.no_ancestry,
        overrides=load_overrides(),
    )
    resolutions = resolver.resolve_all(packages, args.release or None)

    out_dir = Path(args.out_dir)
    write_csv(resolutions, out_dir / "upstream-mapping.csv")
    write_xlsx(resolutions, out_dir / "upstream-mapping.xlsx")

    from collections import Counter
    counts = Counter(r.status.value for r in resolutions)
    print(f"resolved {len(resolutions)} rows")
    for status, count in counts.most_common():
        print(f"  {status:<14} {count}")
    print(f"wrote {out_dir / 'upstream-mapping.csv'}")
    print(f"wrote {out_dir / 'upstream-mapping.xlsx'}")
    return 0


def cmd_compare(args) -> int:
    """Run the full comparison for packages and record the snapshot.

    What debian/upstream.md needs to state a real backlog - present, missing,
    critical - rather than a raw commit count.
    """
    from .services.comparison_service import ComparisonError
    from .services.container import Container

    container = Container()
    failures = 0
    for name in args.package:
        try:
            resolution = container.upstream.resolve(name, args.release)
            result = container.comparison.compare(resolution, refresh=args.refresh)
        except (ComparisonError, Exception) as exc:  # noqa: BLE001 - per package
            failures += 1
            print(f"{name}: {getattr(exc, 'code', type(exc).__name__)}: {exc}",
                  file=sys.stderr)
            continue
        s = result.summary
        print(f"\n{name} ({args.release})")
        print(f"  ARCoS commit        {result.arcos_commit}")
        print(f"  upstream            {result.upstream_repository} @ "
              f"{result.upstream_ref} ({result.upstream_commit})")
        print(f"  upstream base tag   {s.base_tag or 'N/A'}   series {s.series or 'N/A'}")
        print(f"  basis               {s.counts_basis}")
        print(f"  relevant upstream   {s.relevant_upstream}")
        print(f"    already present   {s.definitely_present + s.probably_present} "
              f"(definitely {s.definitely_present}, probably {s.probably_present})")
        print(f"    missing           {s.missing}")
        print(f"    unknown           {s.unknown_presence}")
        print(f"    reverted upstream {s.reverted_upstream}")
        print(f"  critical missing    {s.critical}   stable {s.stable_relevant}")
        print(f"  ARCoS-specific      {s.arcos_only}")
        print(f"  backport detection  {s.backport_detection}")
        if result.debian_patches:
            from .debian.patches import summary_line
            print(f"  Debian patches      {summary_line(result.debian_patches)}")
        for line in result.security_sources:
            print(f"  security source     {line}")
        for warning in result.warnings:
            print(f"  warning: {warning}")
    return 1 if failures else 0


def cmd_approve_content_base(args) -> int:
    """Record a person's approval of a content-matched base tag."""
    from .services.container import Container

    if args.confirm != args.package:
        print(f"--confirm must repeat the package name ({args.package}); nothing "
              f"was recorded.", file=sys.stderr)
        return 2
    container = Container()
    resolution = container.mapping.get(args.package, args.release)
    if resolution is None or resolution.content_match is None:
        print(f"no content match recorded for {args.package}/{args.release}; run "
              f"`apm resolve-release --release {args.release} --package "
              f"{args.package} --no-discover` first", file=sys.stderr)
        return 1
    match = resolution.content_match
    tag = args.tag or match.base_tag
    candidate = next((c for c in match.candidates if c.tag == tag), None)
    if candidate is None:
        print(f"{tag} was not among the tags compared "
              f"({', '.join(c.tag for c in match.candidates[:10])})", file=sys.stderr)
        return 1
    listing = container.verifier.list_refs(resolution.upstream_repository.url)
    sha = listing.tags.get(tag) if listing.ok else None
    if not sha:
        print(f"could not resolve tag {tag} on "
              f"{resolution.upstream_repository.url}: "
              f"{listing.error or 'no such tag'}", file=sys.stderr)
        return 1
    record = container.approvals.approve(args.package, args.release, {
        "repository": resolution.upstream_repository.url,
        "base_tag": tag, "base_sha": sha, "method": candidate.method,
        "score": candidate.score, "files_compared": candidate.files_compared,
        "files_differing": candidate.files_differing,
        "lines_differing": (candidate.lines_added or 0) + (candidate.lines_removed or 0)
        if candidate.lines_added is not None else None,
        "arcos_tree": candidate.arcos_tree,
        "arcos_commit": resolution.arcos_commit,
        "verified_by": args.verified_by,
        "note": args.note or "",
    })
    print(f"approved {args.package}/{args.release}: base {tag} ({sha[:12]}) by "
          f"{record['verified_by']} at {record['verified_at']}")
    print(f"recorded in {container.approvals.path}")
    print(f"now re-resolve: apm resolve-release --release {args.release} "
          f"--package {args.package} --no-discover")
    return 0


def cmd_doctor(args) -> int:
    """Check, without printing any secret, that this host can do the job."""
    from .doctor import run_doctor

    return run_doctor(repositories=args.repo or [], release=args.release,
                      check_manifest=not args.skip_git)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="apm", description="ARCoS package upstream mapping"
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p_discover = sub.add_parser(
        "discover",
        help="read the arrcus_rel manifests -> packages.yaml (APM_PACKAGES_FILE)"
    )
    p_discover.add_argument(
        "--json", action="store_true",
        help="print the discovered packages as JSON (package, repository, path)",
    )
    p_discover.add_argument(
        "--release", help="with --json, list only packages shipping in this release"
    )
    p_discover.set_defaults(func=cmd_discover)

    p_resolve = sub.add_parser(
        "resolve", help="resolve upstreams and write the mapping sheet"
    )
    p_resolve.add_argument("--release", action="append", help="limit to a release")
    p_resolve.add_argument("--package", action="append", help="limit to a package")
    p_resolve.add_argument("--out-dir", default=str(ROOT / "out"))
    p_resolve.add_argument(
        "--no-ancestry", action="store_true",
        help="skip the merge-base probe (faster, but the upstream is unproven)",
    )
    p_resolve.set_defaults(func=cmd_resolve)

    p_release = sub.add_parser(
        "resolve-release",
        help="discover + resolve ONE release and write its own report",
    )
    p_release.add_argument("--release", default="bookworm")
    p_release.add_argument("--out-dir", default=str(ROOT / "out"))
    p_release.add_argument("--package", action="append")
    p_release.add_argument("--no-discover", action="store_true")
    p_release.add_argument("--no-ancestry", action="store_true")
    p_release.set_defaults(func=cmd_resolve_release)

    p_md = sub.add_parser(
        "generate-upstream-md",
        help="render debian/upstream.md for a release; writes nothing remote",
    )
    p_md.add_argument("--release", default="bookworm")
    p_md.add_argument("--branch", default="")
    p_md.add_argument("--package", action="append")
    p_md.add_argument("--out-dir", default=str(ROOT / "out"))
    p_md.add_argument("--include-needs-review", action="store_true")
    p_md.add_argument("--offline", action="store_true")
    p_md.set_defaults(func=cmd_generate_upstream_md)

    p_compare = sub.add_parser(
        "compare", help="run the full comparison and record its snapshot",
    )
    p_compare.add_argument("--release", default="bookworm")
    p_compare.add_argument("--package", action="append", required=True)
    p_compare.add_argument("--refresh", action="store_true",
                           help="discard the workspace and fetch both sides again")
    p_compare.set_defaults(func=cmd_compare)

    p_approve = sub.add_parser(
        "approve-content-base",
        help="approve a content-matched base tag for a fork with no shared history",
    )
    p_approve.add_argument("--release", default="bookworm")
    p_approve.add_argument("--package", required=True)
    p_approve.add_argument("--tag", help="default: the best content match")
    p_approve.add_argument("--verified-by", required=True,
                           help="the person accountable for the decision")
    p_approve.add_argument("--confirm", required=True,
                           help="repeat the package name")
    p_approve.add_argument("--note")
    p_approve.set_defaults(func=cmd_approve_content_base)

    p_doctor = sub.add_parser(
        "doctor", help="check storage, git access and GitHub API access",
    )
    p_doctor.add_argument("--release", default="bookworm")
    p_doctor.add_argument("--repo", action="append",
                          help="owner/name to check the token against")
    p_doctor.add_argument("--skip-git", action="store_true")
    p_doctor.set_defaults(func=cmd_doctor)

    from .publish_upstream_md import add_arguments as publish_arguments

    p_pub = sub.add_parser(
        "publish-upstream-md",
        help="push the reviewed debian/upstream.md files, one branch per "
             "package; never opens a PR (dry run unless --apply)",
    )
    publish_arguments(p_pub)
    p_pub.set_defaults(func=cmd_publish_upstream_md)

    p_report = sub.add_parser(
        "upstream-md-report",
        help="rebuild the consolidated Bookworm/Trixie publishing report",
    )
    p_report.add_argument("--out-dir", default=str(ROOT / "out"))
    p_report.add_argument(
        "--verify", action="store_true",
        help="first check every pushed branch on GitHub (read-only)",
    )
    p_report.set_defaults(func=cmd_upstream_md_report)

    from .automation.cli import add_arguments as automation_arguments

    automation_arguments(sub)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
