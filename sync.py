#!/usr/bin/env python3
"""Sync a local directory to a ModelScope Studio and deep-restart the space."""

import os
import sys
import argparse
from modelscope import HubApi
from modelscope.hub.errors import NotExistError
from restart import restart_studio

STUDIO_REPO_TYPE = "studio"

DEFAULT_IGNORE_PATTERNS = [
    "__pycache__",
    "__pycache__/**",
    "*.pyc",
    ".ms_upload_cache/**",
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


def resolve_studio_id(api: HubApi, studio: str) -> str:
    if "/" in studio:
        return studio
    user = api.whoami()
    return f"{user.username}/{studio}"


def sync_studio(args) -> str:
    if not args.token:
        raise SystemExit(
            "No ModelScope token provided: pass --token or set MODELSCOPE_API_TOKEN."
        )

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
    ignore_patterns = DEFAULT_IGNORE_PATTERNS + split_patterns(args.exclude)

    print(f"Syncing {local_dir} -> https://www.modelscope.cn/studios/{studio_id}")
    try:
        api.upload_folder(
            repo_id=studio_id,
            repo_type=STUDIO_REPO_TYPE,
            folder_path=local_dir,
            commit_message=args.commit_message,
            ignore_patterns=ignore_patterns,
            use_cache=False,
            sync_remote_repo=to_bool(args.sync_remote),
            disable_tqdm=not sys.stdout.isatty(),
        )
    except NotExistError:
        raise SystemExit(
            f"Studio {studio_id} does not exist. "
            "Create it on https://modelscope.cn/studios or pass --create true."
        ) from None

    if to_bool(args.restart):
        print(f"Deep restarting studio {studio_id} ...")
        restart_studio(token=args.token, repo=studio_id, hold=args.hold)

    return studio_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--token",
        default=os.getenv("MODELSCOPE_API_TOKEN"),
        help="ModelScope API token (or set MODELSCOPE_API_TOKEN).",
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
        default="",
        help="Comma/newline separated fnmatch patterns excluded from the sync.",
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
        default="true",
        help="Delete remote files missing locally (true/false, default: true).",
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
