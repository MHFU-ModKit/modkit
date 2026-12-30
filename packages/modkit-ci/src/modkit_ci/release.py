# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Which releases `release.yml` builds assets for, each with the tag it checks out."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable
from typing import Any

from modkit_ci import bundle, registry
from modkit_ci.registry import Module, Registry

# the names of the release's assets, or None when no such release exists
ListAssets = Callable[[str], list[str] | None]


class ReleaseError(RuntimeError):
    """The release listing or the dispatched tag is unusable."""


def leg(reg: Registry, module: Module, tag: str) -> dict[str, Any]:
    """One matrix leg of the asset jobs: the module, its tag and the build steps it needs."""
    return {"module": module.name, "tag": tag, **bundle.needs(reg, module)}


def unfinished(reg: Registry, assets_of: ListAssets) -> list[dict[str, Any]]:
    """The legs of modules whose release at the manifest version lacks assets, one just made too."""
    legs = []
    for module in reg.modules:
        names = assets_of(bundle.tag(module))
        if names is not None and not bundle.complete(reg, module, names):
            legs.append(leg(reg, module, bundle.tag(module)))
    return legs


def dispatched(reg: Registry, name: str, tag: str | None) -> list[dict[str, Any]]:
    """The one leg of a manual re-run: the manifest's tag unless `tag` is given."""
    module = bundle.resolve(reg, name)
    chosen = tag or bundle.tag(module)
    if not chosen.startswith(f"{module.name}-v"):
        raise ReleaseError(f"tag {chosen!r} is not a {module.name} release")
    return [leg(reg, module, chosen)]


def gh_assets(tag: str) -> list[str] | None:
    """The asset names of the GitHub release `tag`; None when there is no such release."""
    proc = subprocess.run(
        ["gh", "release", "view", tag, "--json", "assets", "--jq", "[.assets[].name]"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        return list(json.loads(proc.stdout))
    if "release not found" in proc.stderr:
        return None
    raise ReleaseError(f"gh release view {tag}: {proc.stderr.strip()}")


def _cmd(args: argparse.Namespace) -> int:
    try:
        reg = registry.load(registry.find_root())
        if args.module:
            legs = dispatched(reg, args.module, args.tag)
        else:
            legs = unfinished(reg, gh_assets)
    except (ReleaseError, bundle.BundleError, registry.RegistryError, json.JSONDecodeError) as err:
        print(f"release: {err}", file=sys.stderr)
        return 1
    bundle.write_output("modules", json.dumps(legs, separators=(",", ":")))
    return 0


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the `release-plan` command."""
    parser = sub.add_parser("release-plan", help="the asset legs of a release run, as JSON")
    parser.add_argument(
        "--module", help="module name or path to re-run, default every unfinished one"
    )
    parser.add_argument("--tag", help="tag of the dispatched module, default the manifest's")
    parser.set_defaults(func=_cmd)
