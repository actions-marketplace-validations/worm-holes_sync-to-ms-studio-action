# sync-to-ms-studio-action

A GitHub Action that syncs your repository code to a [ModelScope](https://modelscope.cn) Studio (创空间) via the official PyPI `modelscope` SDK, and then **deep-restarts** the space so the new code takes effect immediately.

## What it does

1. Logs in to ModelScope with your API token (`modelscope.HubApi`).
2. Resolves the studio id (`owner/name`, or `name` → owner defaults to the token account).
3. Optionally creates the studio if it does not exist.
4. Detects changes by comparing local files against the studio (size + content hash). If nothing changed, sync and restart are skipped entirely — set `force: 'true'` to disable this check.
5. Uploads the local directory to the studio repository with overwrite semantics — local files overwrite remote files at the same path, while remote-only files are kept. Set `sync-remote: 'true'` for mirror mode, which additionally deletes remote files that no longer exist locally — **except** remote files matching `exclude`, which are always kept.
6. Deep-restarts the studio (reset + restart via the studio status API, waiting until it is `Running` again).

## Usage

```yaml
name: sync-to-modelscope

on:
  push:
    branches: [main]

jobs:
  sync:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5

      - uses: worm-holes/sync-to-ms-studio-action@main
        with:
          token: ${{ secrets.MS_TOKEN }}
          studio: my-studio            # optional, defaults to the GitHub repo name
          create: 'true'               # optional, create the studio when missing
          title: My Demo               # optional, used when creating
```

> Note: the action assumes the calling workflow has checked out the repository first (`actions/checkout@v5`). It syncs the whole workspace (`local-dir: '.'`) by default.

### Creating a ModelScope API token

1. Sign in at [modelscope.cn](https://modelscope.cn).
2. Go to [我的访问令牌 (Access Token)](https://modelscope.cn/my/myaccesstoken), create a token with **write** permission.
3. Add it as a secret of your repository/org, e.g. `MS_TOKEN`.

## Inputs

| Input            | Required | Default                                    | Description                                                                                                                                                                            |
| ---------------- | -------- | ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `token`          | yes      | -                                          | ModelScope API token with write permission.                                                                                                                                            |
| `studio`         | no       | `github.event.repository.name`             | Studio id: `owner/name` or just `name` (owner defaults to the token account).                                                                                                          |
| `local-dir`      | no       | `.`                                        | Local directory to sync, relative to the workspace.                                                                                                                                    |
| `exclude`        | no       | `README.md,LICENSE,requirements.txt,.git*` | Entries excluded from the sync: folder/file names (matched at any depth, like `.gitignore`) or fnmatch wildcards, e.g. `assets,*.log,docs/private/**`. Set to `''` to sync everything. |
| `create`         | no       | `false`                                    | Create the studio when it does not exist.                                                                                                                                              |
| `visibility`     | no       | `public`                                   | Studio visibility when creating: `public` / `private`.                                                                                                                                 |
| `title`          | no       | `''`                                       | Display name of the studio, used when creating.                                                                                                                                        |
| `description`    | no       | `''`                                       | Description of the studio, used when creating.                                                                                                                                         |
| `commit-message` | no       | `Sync from GitHub Actions`                 | Commit message of the sync commit.                                                                                                                                                     |
| `sync-remote`    | no       | `false`                                    | Overwrite-style sync by default (remote extras are kept). Set `true` to delete remote files missing locally (mirror sync); remote files matching `exclude` are always kept.            |
| `force`          | no       | `false`                                    | Skip change detection and always sync + restart. By default, sync and restart are skipped when nothing changed.                                                                        |
| `restart`        | no       | `true`                                     | Deep restart the studio after syncing.                                                                                                                                                 |

## Full example

```yaml
name: sync-to-modelscope

on:
  push:
    branches: [main]

jobs:
  sync:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5

      - uses: worm-holes/sync-to-ms-studio-action@main
        with:
          token: ${{ secrets.MS_TOKEN }}
          studio: my-org/my-studio
          exclude: 'assets,*.log,docs/private/**'
          create: 'true'
          visibility: 'private'
          title: My Studio
          description: Synced from GitHub by sync-to-ms-studio-action
          commit-message: 'chore: sync from GitHub Actions'
          restart: 'true'
```

## Notes

- `exclude` defaults to `README.md,LICENSE,requirements.txt,.git*` (`.git*` also covers `.gitignore`, `.github`, ...). On top of that, `.git`, `.cache`, `__pycache__` and `*.pyc` are always excluded.
- `exclude` accepts folder/file names (matched at any depth, like `.gitignore`) as well as fnmatch wildcards — e.g. `exclude: 'assets,*.log,docs/private/**'`.
- Change detection: the action compares local files with the studio (size, then sha256 / git blob id when available). Text files are compared with CRLF normalized to LF, so a CRLF checkout vs. an LF studio is not treated as a change. When nothing changed, sync and restart are skipped; use `force: 'true'` to always sync + restart.
- The deep restart is performed by calling the studio reset/restart API and polling the status until the space is `Running` (see [`restart.py`](restart.py)).
- The action runs on `ubuntu-latest` with Python 3.11 and installs the `modelscope` SDK on the fly.

## Run locally

```bash
pip install -r requirements.txt
python sync.py --token <MS_TOKEN> --studio owner/name --local-dir .
```

---

## 中文说明

本 Action 会使用 PyPI 上的 `modelscope` SDK，把你仓库里的代码同步到 ModelScope 创空间，并在同步完成后对创空间执行**深度重启**（reset + restart，轮询等待空间重新变为 `Running`）。

- 使用前提：工作流里先执行 `actions/checkout@v5` 检出代码。
- `studio` 输入可以只写创空间名字（默认用 GitHub 仓库名），owner 自动取 token 对应的账号；也可以写全 `owner/name`。
- 需要在 [modelscope.cn](https://modelscope.cn/my/myaccesstoken) 创建具备写权限的访问令牌，并存入仓库 Secrets。
- **变更检测**：会先比对本地文件与创空间（大小、内容哈希），代码没有任何变化时直接跳过同步和重启；文本文件比对时会把 CRLF 归一为 LF（本地 CRLF、远端 LF 不算变化）。如需要每次强制同步+重启，设 `force: 'true'`。
- 默认是**覆盖式同步**：本地文件覆盖远端同名文件，不删除远端多余文件；如需完全镜像（删除远端多余文件），设 `sync-remote: 'true'`，且**匹配 `exclude` 的远端文件始终保留**、不会被镜像删除。
- `exclude` 默认值为 `README.md,LICENSE,requirements.txt,.git*`（`.git*` 同时覆盖 `.gitignore`、`.github` 等）；此外 `.git`、`.cache`、`__pycache__`、`*.pyc` 始终排除。
- `exclude` 支持指定要排除的文件夹名/文件名（任意层级生效，类似 `.gitignore`），也支持 fnmatch 通配符，例如 `exclude: 'assets,*.log,docs/private/**'`。

```yaml
- uses: worm-holes/sync-to-ms-studio-action@main
  with:
    token: ${{ secrets.MS_TOKEN }}
    studio: my-studio
    create: 'true'
    restart: 'true'
```

## License

[Apache-2.0](./LICENSE)
