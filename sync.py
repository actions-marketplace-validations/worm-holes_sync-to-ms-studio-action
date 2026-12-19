#!/usr/bin/env python3
"""Sync a local directory to a ModelScope Studio and deep-restart the space."""

import os
import sys
import argparse
import fnmatch
from pathlib import Path
from modelscope import HubApi
from modelscope.hub.errors import NotExistError
from restart import restart_studio

STUDIO_REPO_TYPE = "studio"

DEFAULT_IGNORE_PATTERNS = [
    "__pycache__",
    ".ms_upload_cache",
    "*.pyc",
]


def to_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def split_patterns(value: str) -> list:
    return [
        item.strip()
        for item in str(value or "").replace(",", "\n").splitlines()
        if item.strip()
    ]


def normalize_ignore_patterns(patterns: list) -> list:
    """Expand literal file/folder names to match at any depth.

    The SDK matches fnmatch patterns against posix relative paths, so a bare
    name like "assets" would only match the root entry. Expand slash-less
    names the way .gitignore does (any depth), and path-like names to the
    entry itself plus everything under it.
    """
    expanded = []
    for pattern in patterns:
        pattern = pattern.strip().replace("\\", "/")
        while pattern.startswith("./"):
            pattern = pattern[2:]
        pattern = pattern.rstrip("/")
        if not pattern:
            continue
        if any(ch in pattern for ch in "*?["):
            expanded.append(pattern)
        elif "/" in pattern:
            expanded.extend([pattern, f"{pattern}/*"])
        else:
            expanded.extend(
                [pattern, f"{pattern}/*", f"**/{pattern}", f"**/{pattern}/*"]
            )
    return list(dict.fromkeys(expanded))


def collect_local_paths(local_dir: str) -> set:
    """All file paths on disk relative to local_dir (posix), unfiltered.

    Mirrors the SDK's orphan-detection baseline: every file present locally
    (including excluded ones) counts as "not an orphan".
    """
    folder = Path(local_dir).resolve()
    return {
        path.relative_to(folder).as_posix()
        for path in folder.glob("**/*")
        if path.is_file()
    }


def mirror_remote(
    api: HubApi,
    studio_id: str,
    local_dir: str,
    ignore_patterns: list,
    commit_message: str,
) -> int:
    """Delete remote files missing locally, protecting exclude-pattern matches.

    The SDK's built-in sync deletes every remote-only file, even ones covered
    by ignore patterns. Here orphans are computed against the unfiltered local
    set and any orphan matching an ignore pattern is kept, so `exclude`
    protects remote files on both the upload and the delete side.
    """
    remote_paths = {
        file.path
        for file in api.list_repo_files(studio_id, STUDIO_REPO_TYPE, recursive=True)
        if file.type != "tree"
    }
    local_paths = collect_local_paths(local_dir)
    orphans = remote_paths - local_paths
    protected = {
        path
        for path in orphans
        if any(fnmatch.fnmatch(path, pattern) for pattern in ignore_patterns)
    }
    to_delete = sorted(orphans - protected)

    if protected:
        print(
            f"Mirror sync: keeping {len(protected)} remote file(s) "
            "matched by exclude patterns: " + ", ".join(sorted(protected))
        )
    if not to_delete:
        print("Mirror sync: no remote files to delete.")
        return 0

    print(f"Mirror sync: deleting {len(to_delete)} remote file(s) missing locally ...")
    api.delete_files(
        studio_id,
        STUDIO_REPO_TYPE,
        file_paths=to_delete,
        commit_message=f"{commit_message} (sync: delete {len(to_delete)} file(s))",
    )
    return len(to_delete)


def resolve_studio_id(api: HubApi, studio: str) -> str:
    if "/" in studio:
        return studio
    user = api.whoami()
    return f"{user.username}/{studio}"


def sync_studio(args) -> str:
    if not args.token:
        raise SystemExit("No ModelScope token provided: pass --token or set MS_TOKEN.")

    api = HubApi(token=args.token)
    studio_id = resolve_studio_id(api, args.studio)

    if to_bool(args.create) and not api.repo_exists(
        studio_id, repo_type=STUDIO_REPO_TYPE
    ):
        print(f"Studio {studio_id} does not exist, creating it ...")
        api.create_repo(
            studio_id,
            repo_type=STUDIO_REPO_TYPE,
            visibility=args.visibility or "public",
            chinese_name=args.title or None,
            description=args.description or None,
        )

    local_dir = os.path.abspath(args.local_dir)
    ignore_patterns = normalize_ignore_patterns(
        DEFAULT_IGNORE_PATTERNS + split_patterns(args.exclude)
    )
    sync_remote = to_bool(args.sync_remote)

    print(
        f"Syncing {local_dir} -> https://www.modelscope.cn/studios/{studio_id} "
        f"(mode: {'mirror' if sync_remote else 'overwrite'})"
    )
    try:
        api.upload_folder(
            repo_id=studio_id,
            repo_type=STUDIO_REPO_TYPE,
            folder_path=local_dir,
            commit_message=args.commit_message,
            ignore_patterns=ignore_patterns,
            use_cache=False,
            sync_remote_repo=False,
            disable_tqdm=not sys.stdout.isatty(),
        )
    except NotExistError:
        raise SystemExit(
            f"Studio {studio_id} does not exist. "
            "Create it on https://modelscope.cn/studios or pass --create true."
        ) from None

    if sync_remote:
        mirror_remote(api, studio_id, local_dir, ignore_patterns, args.commit_message)

    if to_bool(args.restart):
        print(f"Deep restarting studio {studio_id} ...")
        restart_studio(token=args.token, repo=studio_id, hold=args.hold)

    return studio_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--token",
        default=os.getenv("MS_TOKEN"),
        help="ModelScope API token (or set MS_TOKEN).",
    )
    parser.add_argument(
        "--studio",
        default=os.getenv("INPUT_STUDIO") or os.getenv("GITHUB_REPOSITORY"),
        help='ModelScope studio id: "owner/name" or just "name" (owner defaults to the token account).',
    )
    parser.add_argument(
        "--local-dir",
        default=".",
        help="Local directory to sync (default: current directory).",
    )
    parser.add_argument(
        "--exclude",
        default="README.md,LICENSE,requirements.txt,.git*",
        help="Comma/newline separated entries excluded from the sync: "
        "folder/file names (matched at any depth) or fnmatch wildcards "
        '(e.g. "assets,*.log,docs/private/**", default: '
        '"README.md,LICENSE,requirements.txt,.git*").',
    )
    parser.add_argument(
        "--create",
        default="false",
        help="Create the studio when it does not exist (true/false, default: false).",
    )
    parser.add_argument(
        "--visibility",
        default="public",
        help="Studio visibility used when creating: public/private (default: public).",
    )
    parser.add_argument(
        "--title",
        default="",
        help="Display name of the studio used when creating.",
    )
    parser.add_argument(
        "--description",
        default="",
        help="Description of the studio used when creating.",
    )
    parser.add_argument(
        "--commit-message",
        default="Sync from GitHub Actions",
        help="Commit message of the sync commit.",
    )
    parser.add_argument(
        "--sync-remote",
        default="false",
        help="Mirror sync when true: delete remote files missing locally, "
        "but keep remote files matching --exclude (default: false = "
        "overwrite-style sync, remote extras are kept).",
    )
    parser.add_argument(
        "--restart",
        default="true",
        help="Deep restart the studio after syncing (true/false, default: true).",
    )
    parser.add_argument(
        "--hold",
        type=int,
        default=5,
        help="Seconds to wait between restart status polls (default: 5).",
    )
    args = parser.parse_args()

    studio_id = sync_studio(args)
    print(f"Done: https://www.modelscope.cn/studios/{studio_id}")


if __name__ == "__main__":
    main()
