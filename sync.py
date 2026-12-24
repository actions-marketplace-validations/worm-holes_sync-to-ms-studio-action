#!/usr/bin/env python3
"""Sync a local directory to a ModelScope repo (Studio/Model/Dataset).

Studios are deep-restarted after syncing when changes were detected;
models and datasets are only synced, never restarted.
"""

import os
import sys
import fnmatch
import hashlib
import argparse
from pathlib import Path
from types import SimpleNamespace
from modelscope import HubApi
from modelscope.hub.errors import NotExistError
from modelscope_hub.constants import (
    DEFAULT_IGNORE_PATTERNS as SDK_DEFAULT_IGNORE_PATTERNS,
)
from restart import restart_studio

STUDIO_REPO_TYPE = "studio"
REPO_TYPES = ("studio", "model", "dataset")
REPO_TYPE_INFO = {
    "studio": {"label": "Studio", "url": "studios"},
    "model": {"label": "Model", "url": "models"},
    "dataset": {"label": "Dataset", "url": "datasets"},
}
DEFAULT_IGNORE_PATTERNS = [
    "__pycache__",
    ".ms_upload_cache",
    ".ms_upload_progress",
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


def normalize_ignore_patterns(patterns: list[str]) -> list:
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


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def git_blob_sha1(path: Path) -> str:
    size = path.stat().st_size
    digest = hashlib.sha1(f"blob {size}\0".encode())
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def file_sha256_crlf_normalized(path: Path) -> str | None:
    """sha256 of a text file with CRLF normalized to LF; None for binary
    files (anything containing a NUL byte).
    """
    digest = hashlib.sha256()
    carry = b""
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            if b"\x00" in chunk:
                return None
            if carry:
                chunk = carry + chunk
                carry = b""
            if chunk.endswith(b"\r"):
                carry = b"\r"
                chunk = chunk[:-1]

            digest.update(chunk.replace(b"\r\n", b"\n"))

    if carry:
        digest.update(carry)
    return digest.hexdigest()


def entry_is_changed(entry, local_file: Path) -> bool:
    """True unless the remote entry provably matches the local file.
    Prefer the server sha256, then the git blob id; when neither hash is
    available the file is conservatively treated as changed so a stale
    studio can never be skipped. Text files are also compared with CRLF
    normalized to LF: a GitHub checkout may store CRLF while the studio
    holds the identical code with LF endings.
    """
    if entry.sha256:
        if (
            entry.size == local_file.stat().st_size
            and file_sha256(local_file) == entry.sha256
        ):
            return False

        normalized = file_sha256_crlf_normalized(local_file)
        return normalized is None or normalized != entry.sha256

    if entry.size != local_file.stat().st_size:
        return True
    if entry.blob_id:
        return git_blob_sha1(local_file) != entry.blob_id

    return True


def parse_studio_files(body: dict) -> dict:
    """Parse the studio repo/files response into {path: entry} for blobs."""
    entries = (body.get("Data") or {}).get("Files") or []
    remote = {}
    for entry in entries:
        if entry.get("Type") == "tree":
            continue

        path = entry.get("Path") or ""
        remote[path] = SimpleNamespace(
            path=path,
            size=int(entry.get("Size") or 0),
            sha256=entry.get("Sha256") or None,
            blob_id=None,
        )

    return remote


def fetch_remote_files(api: HubApi, repo_id: str, repo_type: str) -> dict:
    """Remote blob listing of a repo, via the authenticated SDK session.

    Studios must use the singular /api/v1/studio/... namespace (the SDK
    routes studio reads to /api/v1/studios/..., which the server answers
    with 404). Models and datasets go through the SDK's own listing, which
    handles pagination and truncation.
    """
    if repo_type != STUDIO_REPO_TYPE:
        return {
            entry.path: SimpleNamespace(
                path=entry.path,
                size=entry.size,
                sha256=entry.sha256,
                blob_id=entry.blob_id,
            )
            for entry in api.list_repo_files(
                repo_id, repo_type=repo_type, revision="master", recursive=True
            )
            if entry.path and entry.type != "tree"
        }

    endpoint = getattr(api, "endpoint", None) or "https://www.modelscope.cn"
    resp = api.session.get(
        f"{endpoint}/api/v1/studio/{repo_id}/repo/files",
        params={"Revision": "master", "Recursive": "True"},
        timeout=30,
    )
    if resp.status_code == 404:
        raise NotExistError(f"Studio {repo_id} does not exist")

    resp.raise_for_status()
    return parse_studio_files(resp.json())


def collect_upload_paths(local_dir: str, upload_ignore: list) -> list:
    """Local files eligible for upload (not matching upload_ignore), sorted."""
    folder = Path(local_dir).resolve()
    return sorted(
        path.relative_to(folder).as_posix()
        for path in folder.glob("**/*")
        if path.is_file()
        and not any(
            fnmatch.fnmatch(path.relative_to(folder).as_posix(), pattern)
            for pattern in upload_ignore
        )
    )


def compute_upload_changes(
    remote_files: dict, upload_paths: list, local_dir: str
) -> list:
    """Upload candidates that are new or differ from remote."""
    folder = Path(local_dir).resolve()
    return [
        relpath
        for relpath in upload_paths
        if relpath not in remote_files
        or entry_is_changed(remote_files[relpath], folder / relpath)
    ]


def compute_deletions(
    remote_files: dict, local_dir: str, ignore_patterns: list
) -> list:
    """Remote files to delete in mirror mode, protecting exclude matches."""
    local_paths = collect_local_paths(local_dir)
    orphans = set(remote_files) - local_paths
    protected = {
        path
        for path in orphans
        if any(fnmatch.fnmatch(path, pattern) for pattern in ignore_patterns)
    }
    if protected:
        print(
            f"Mirror sync: keeping {len(protected)} remote file(s) "
            "matched by exclude patterns: " + ", ".join(sorted(protected))
        )

    return sorted(orphans - protected)


def compute_wipe_deletions(remote_files: dict, ignore_patterns: list) -> list:
    """Every remote file except exclude-protected ones.

    Used for the default clear-then-overlay sync: the remote repo is first
    emptied of anything not matched by the exclude patterns so no stale or
    leftover file survives, before the local files are uploaded on top.
    """
    protected = {
        path
        for path in remote_files
        if any(fnmatch.fnmatch(path, pattern) for pattern in ignore_patterns)
    }
    if protected:
        print(
            f"Keeping {len(protected)} remote file(s) matched by exclude patterns: "
            + ", ".join(sorted(protected))
        )

    return sorted(set(remote_files) - protected)


def delete_remote(
    api: HubApi, repo_id: str, repo_type: str, deletions: list, commit_message: str
) -> int:
    if not deletions:
        print("No remote files to delete.")
        return 0

    print(f"Deleting {len(deletions)} remote file(s) ...")
    api.delete_files(
        repo_id,
        repo_type,
        file_paths=deletions,
        commit_message=f"{commit_message} (sync: delete {len(deletions)} file(s))",
    )
    return len(deletions)


def resolve_repo_id(api: HubApi, repo: str) -> str:
    if "/" in repo:
        return repo

    user = api.whoami()
    return f"{user.username}/{repo}"


def repo_url(repo_id: str, repo_type: str) -> str:
    return f"https://www.modelscope.cn/{REPO_TYPE_INFO[repo_type]['url']}/{repo_id}"


def sync_repo(args) -> str:
    if not args.token:
        raise SystemExit("No ModelScope token provided: pass --token or set MS_TOKEN.")

    repo_type = (args.repo_type or STUDIO_REPO_TYPE).strip().lower()
    if repo_type not in REPO_TYPES:
        raise SystemExit(
            f"Invalid repo type {repo_type!r}: expected one of {', '.join(REPO_TYPES)}."
        )

    label = REPO_TYPE_INFO[repo_type]["label"]
    is_studio = repo_type == STUDIO_REPO_TYPE

    api = HubApi(token=args.token)
    api.login(args.token)
    repo_id = resolve_repo_id(api, args.studio)
    if to_bool(args.create) and not api.repo_exists(repo_id, repo_type=repo_type):
        print(f"{label} {repo_id} does not exist, creating it ...")
        api.create_repo(
            repo_id,
            repo_type=repo_type,
            visibility=args.visibility or "public",
            chinese_name=args.title or None,
            description=args.description or None,
        )

    local_dir = os.path.abspath(args.local_dir)
    ignore_patterns = normalize_ignore_patterns(
        DEFAULT_IGNORE_PATTERNS + split_patterns(args.exclude)
    )
    # upload_folder internally appends its own defaults (.git/.cache/...);
    # mirror them here so change detection and upload see the same set.
    upload_ignore = ignore_patterns + SDK_DEFAULT_IGNORE_PATTERNS
    sync_remote = to_bool(args.sync_remote)
    force = to_bool(args.force)
    try:
        remote_files = fetch_remote_files(api, repo_id, repo_type)
    except NotExistError:
        raise SystemExit(
            f"{label} {repo_id} does not exist. "
            f"Create it on {repo_url(repo_id, repo_type)} or pass --create true."
        ) from None

    upload_paths = collect_upload_paths(local_dir, upload_ignore)
    if not force:
        upload_changes = compute_upload_changes(remote_files, upload_paths, local_dir)
        if sync_remote:
            deletions = compute_deletions(remote_files, local_dir, ignore_patterns)
            skip = not upload_changes and not deletions
        else:
            deletions = compute_wipe_deletions(remote_files, ignore_patterns)
            extras = sorted(set(deletions) - set(upload_paths))
            skip = not upload_changes and not extras

        if skip:
            suffix = " and restart" if is_studio else ""
            print(f"No changes detected on {repo_id} — skipping sync{suffix}.")
            return repo_id
        print(
            f"Changes detected: {len(upload_changes)} file(s) to upload"
            + (f", {len(deletions)} to delete" if deletions else "")
        )
        if upload_changes:
            preview = ", ".join(upload_changes[:10])
            if len(upload_changes) > 10:
                preview += f", ... ({len(upload_changes) - 10} more)"

            print(f"Changed files: {preview}")

    else:
        print("Force mode: skipping change detection.")
        deletions = (
            compute_deletions(remote_files, local_dir, ignore_patterns)
            if sync_remote
            else compute_wipe_deletions(remote_files, ignore_patterns)
        )

    print(
        f"Syncing {local_dir} -> {repo_url(repo_id, repo_type)} "
        f"(mode: {'mirror' if sync_remote else 'clear + overlay'})"
    )
    try:
        if not sync_remote:
            # Clear-then-overlay: remove every remote file that is not matched
            # by exclude first, so nothing stale survives, then upload.
            delete_remote(api, repo_id, repo_type, deletions, args.commit_message)

        if upload_paths:
            api.upload_folder(
                repo_id=repo_id,
                repo_type=repo_type,
                folder_path=local_dir,
                commit_message=args.commit_message,
                ignore_patterns=ignore_patterns,
                use_cache=False,
                sync_remote_repo=False,
                disable_tqdm=not sys.stdout.isatty(),
            )

        else:
            print("No local files to upload (everything excluded).")

    except NotExistError:
        raise SystemExit(
            f"{label} {repo_id} does not exist. "
            f"Create it on {repo_url(repo_id, repo_type)} or pass --create true."
        ) from None

    if sync_remote:
        delete_remote(api, repo_id, repo_type, deletions, args.commit_message)

    if is_studio and to_bool(args.restart):
        print(f"Deep restarting studio {repo_id} ...")
        restart_studio(token=args.token, repo=repo_id, hold=args.hold)

    return repo_id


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
        help='ModelScope repo id: "owner/name" or just "name" (owner defaults to the token account).',
    )
    parser.add_argument(
        "--repo-type",
        default=os.getenv("INPUT_REPO-TYPE") or STUDIO_REPO_TYPE,
        help="ModelScope repo type: studio, model or dataset (default: studio). "
        "Only studios are deep-restarted after syncing.",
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
        help="Create the repo when it does not exist (true/false, default: false).",
    )
    parser.add_argument(
        "--visibility",
        default="public",
        help="Repo visibility used when creating: public/private (default: public).",
    )
    parser.add_argument(
        "--title",
        default="",
        help="Display name of the repo used when creating.",
    )
    parser.add_argument(
        "--description",
        default="",
        help="Description of the repo used when creating.",
    )
    parser.add_argument(
        "--commit-message",
        default="Sync from GitHub Actions",
        help="Commit message of the sync commit.",
    )
    parser.add_argument(
        "--sync-remote",
        default="false",
        help="Mirror sync when true: upload, then delete remote files "
        "missing locally, keeping remote files matching --exclude. "
        "Default (false): clear + overlay - every remote file not "
        "matching --exclude is deleted first, then the local files are "
        "uploaded, so nothing stale survives.",
    )
    parser.add_argument(
        "--force",
        default="false",
        help="Skip change detection and always sync (studios also always restart) "
        "(true/false, default: false).",
    )
    parser.add_argument(
        "--restart",
        default="true",
        help="Deep restart the studio after syncing when changes were detected "
        "(studios only, true/false, default: true).",
    )
    parser.add_argument(
        "--hold",
        type=int,
        default=5,
        help="Seconds to wait between restart status polls (default: 5).",
    )
    args = parser.parse_args()
    args.repo_type = (args.repo_type or STUDIO_REPO_TYPE).strip().lower()
    repo_id = sync_repo(args)
    print(f"Done: {repo_url(repo_id, args.repo_type)}")


if __name__ == "__main__":
    main()
