# sync-to-ms-studio-action

A GitHub Action that syncs your repository code to a [ModelScope](https://modelscope.cn) Studio (创空间) via the official PyPI `modelscope` SDK, and then **deep-restarts** the space so the new code takes effect immediately.

## What it does

1. Logs in to ModelScope with your API token (`modelscope.HubApi`).
2. Resolves the studio id (`owner/name`, or `name` → owner defaults to the token account).
3. Optionally creates the studio if it does not exist.
4. Uploads the local directory to the studio repository with `upload_folder(..., sync_remote_repo=True)` — remote files that no longer exist locally are deleted, so the space is a true mirror of your repo.
5. Deep-restarts the studio (reset + restart via the studio status API, waiting until it is `Running` again).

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
      - uses: actions/checkout@v4

      - uses: worm-holes/sync-to-ms-studio-action@v1
        with:
          token: ${{ secrets.MODELSCOPE_API_TOKEN }}
          studio: my-studio            # optional, defaults to the GitHub repo name
          create: 'true'               # optional, create the studio when missing
          title: My Demo               # optional, used when creating
```

> Note: the action assumes the calling workflow has checked out the repository first (`actions/checkout@v4`). It syncs the whole workspace (`local-dir: '.'`) by default.

### Creating a ModelScope API token

1. Sign in at [modelscope.cn](https://modelscope.cn).
2. Go to [我的访问令牌 (Access Token)](https://modelscope.cn/my/myaccesstoken), create a token with **write** permission.
3. Add it as a secret of your repository/org, e.g. `MODELSCOPE_API_TOKEN`.

## Inputs

| Input            | Required | Default                        | Description                                                                                                                                            |
| ---------------- | -------- | ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `token`          | yes      | -                              | ModelScope API token with write permission.                                                                                                            |
| `studio`         | no       | `github.event.repository.name` | Studio id: `owner/name` or just `name` (owner defaults to the token account).                                                                          |
| `local-dir`      | no       | `.`                            | Local directory to sync, relative to the workspace.                                                                                                    |
| `exclude`        | no       | `.github/**`                   | Entries excluded from the sync: folder/file names (matched at any depth, like `.gitignore`) or fnmatch wildcards, e.g. `assets,*.log,docs/private/**`. |
| `create`         | no       | `false`                        | Create the studio when it does not exist.                                                                                                              |
| `visibility`     | no       | `public`                       | Studio visibility when creating: `public` / `private`.                                                                                                 |
| `title`          | no       | `''`                           | Display name of the studio, used when creating.                                                                                                        |
| `description`    | no       | `''`                           | Description of the studio, used when creating.                                                                                                         |
| `commit-message` | no       | `Sync from GitHub Actions`     | Commit message of the sync commit.                                                                                                                     |
| `sync-remote`    | no       | `true`                         | Delete remote files that are missing locally (true sync).                                                                                              |
| `restart`        | no       | `true`                         | Deep restart the studio after syncing.                                                                                                                 |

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
      - uses: actions/checkout@v4

      - uses: worm-holes/sync-to-ms-studio-action@v1
        with:
          token: ${{ secrets.MODELSCOPE_API_TOKEN }}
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

- `.git`, `.cache` and `__pycache__` are excluded from the sync by default.
- `exclude` accepts folder/file names (matched at any depth, like `.gitignore`) as well as fnmatch wildcards — e.g. `exclude: 'assets,*.log,docs/private/**'`.
- The deep restart is performed by calling the studio reset/restart API and polling the status until the space is `Running` (see [`restart.py`](restart.py)).
- The action runs on `ubuntu-latest` with Python 3.11 and installs the `modelscope` SDK on the fly.

## Run locally

```bash
pip install -r requirements.txt
python sync.py --token <MODELSCOPE_API_TOKEN> --studio owner/name --local-dir .
```

---

## 中文说明

本 Action 会使用 PyPI 上的 `modelscope` SDK，把你仓库里的代码同步到 ModelScope 创空间，并在同步完成后对创空间执行**深度重启**（reset + restart，轮询等待空间重新变为 `Running`）。

- 使用前提：工作流里先执行 `actions/checkout@v4` 检出代码。
- `studio` 输入可以只写创空间名字（默认用 GitHub 仓库名），owner 自动取 token 对应的账号；也可以写全 `owner/name`。
- 需要在 [modelscope.cn](https://modelscope.cn/my/myaccesstoken) 创建具备写权限的访问令牌，并存入仓库 Secrets。
- 默认会把远端不存在的文件删除（`sync-remote: 'true'`），保证创空间和仓库代码完全一致；如不需要可设为 `'false'`。
- 默认排除 `.git`、`.cache`、`__pycache__`、`.github` 等目录。
- `exclude` 支持指定要排除的文件夹名/文件名（任意层级生效，类似 `.gitignore`），也支持 fnmatch 通配符，例如 `exclude: 'assets,*.log,docs/private/**'`。

```yaml
- uses: worm-holes/sync-to-ms-studio-action@v1
  with:
    token: ${{ secrets.MODELSCOPE_API_TOKEN }}
    studio: my-studio
    create: 'true'
    restart: 'true'
```

## License

[Apache-2.0](LICENSE)
