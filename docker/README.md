## 使用预构建镜像

GitHub Container Registry 每个新版本发布一个镜像 `ghcr.io/amchii/tg-signer:<tag>`，
包含 CLI、API Server、Web 控制台、YAML 支持和 `tgcrypto`，支持 `linux/amd64` 和 `linux/arm64`。
推送版本标签后，GitHub Actions 会核对标签与包版本，检查发行包并运行测试。全部通过后才会发布 PyPI 包和 Docker 镜像。
标签支持可选的 `v` 前缀和 `a1`、`b1`、`rc1` 等预发布后缀。只有 `X.Y.Z` 或 `vX.Y.Z` 格式的稳定版标签会更新 `latest`。

以下示例请将 `<tag>` 换成实际版本号。已发布的 `0.10.0b1` 仍使用双镜像，
该版本的 API Server 请用 `0.10.0b1-api`，升级到后续版本时去掉 `-api` 后缀。

### 启动 API Server 和 Web 控制台

默认启动单 worker API Server，无需准备 `start.sh`。

```sh
image='ghcr.io/amchii/tg-signer:<tag>'
docker run -d --name tg-signer \
  --volume "$PWD:/opt/tg-signer" \
  --publish 127.0.0.1:8080:8080 \
  "$image"
```

打开 [Web 控制台](http://127.0.0.1:8080/console/)，输入挂载目录下 `.signer/api.token` 中自动生成的 Token。
也可以在启动容器时通过 `TG_SIGNER_API_TOKEN` 指定 Token。容器通过 `/api/v1/health/ready` 检查服务状态。

容器重启或重建时复用同一挂载目录，API Server 会自动恢复之前运行中的持久任务。
已暂停的任务在重启后保持暂停，已停止的任务和一次性任务不会恢复。

控制台「设置」中保存的默认账户、日志级别和 Telegram 代理写入挂载目录下的
`.signer/server_settings.json`。修改代理后需要重启容器。使用 `--proxy` 或
`TG_PROXY` 时，控制台只显示生效的代理主机和端口。文件可能包含代理密码，
请妥善保管挂载目录。自动化配置可用 JSON 或 YAML，本仓库的 GHCR 构建同时安装这两种格式的依赖。

### 运行 CLI

如果上面的服务已经启动，可用 `docker exec tg-signer tg-signer server tasks` 查看托管任务。

要独立运行 CLI，在镜像名后追加命令即可覆盖默认启动命令。长期运行 CLI 任务时加上 `--no-healthcheck`，
避免 Docker 在没有 HTTP 服务时将容器标为不健康。

```sh
docker run --rm --volume "$PWD:/opt/tg-signer" "$image" tg-signer list
docker run -d --name tg-signer-cli --no-healthcheck \
  --volume "$PWD:/opt/tg-signer" \
  "$image" tg-signer run my_sign
```

### 手动测试推送

在 GitHub Actions 中手动运行 `Publish Docker Image`，将 `ref` 设为要构建的分支、提交或标签，
将 `image_tag` 设为测试标签（例如 `manual-test`）。只推送指定标签，不更新 `latest`，也不触发 PyPI 发布。

## 本地构建

在仓库根目录执行以下命令可用当前源码构建与 GHCR 相同的镜像。

```sh
docker build -f docker/GHCR.Dockerfile -t tg-signer:local .
```

### 使用 PyPI 安装包和启动脚本

下面的 `Dockerfile`、`CN.Dockerfile` 和 Compose 示例在 `docker/` 目录中运行。
先在该目录创建 `start.sh`。

```sh
# 首次配置时使用，后续注释掉
sleep infinity

# 配置完成后取消注释
# tg-signer run mytasks
```

* ### 构建镜像：

    ```sh
    docker build -t tg-signer:latest -f CN.Dockerfile .
    ```

* ### 运行

    ```sh
    docker run -d --name tg-signer --volume $PWD:/opt/tg-signer --env TG_PROXY=socks5://172.17.0.1:7890 tg-signer:latest bash start.sh
    ```

* ### 指定时区

    调度命令会按 `TZ -> Python 本地时区 -> Asia/Shanghai` 的顺序解析时区。
    如果希望容器内的签到时间按指定时区计算，运行时传入 `TZ` 即可。
    构建镜像时也可以通过 `TZ` 参数让容器的系统时区保持一致，例如：

    ```sh
    docker build --build-arg TZ=Europe/Paris -t tg-signer:latest -f CN.Dockerfile .
    ```

    运行容器时再次设置环境变量确保 `TZ` 传递进去：

    ```sh
    docker run -d --name tg-signer \
      --volume $PWD:/opt/tg-signer \
      --env TG_PROXY=socks5://172.17.0.1:7890 \
      --env TZ=Europe/Paris \
      tg-signer:latest bash start.sh
    ```

## 或使用Docker Compose

```sh
docker-compose up -d
```

### 可选：调整时区

通过 `TZ` 环境变量可以在启动和构建期间一致地设置时区。运行时会优先读取 `TZ`；如果未设置，则回退到 Python 本地时区，再回退到 `Asia/Shanghai`。示例：

```sh
TZ=Europe/Paris docker compose up -d
```

如果还需要让镜像内的系统时区文件一起更新（例如从 `docker compose build` 构建自定义镜像），也可以在构建时加上同样的 `TZ` 环境变量：

```sh
TZ=Europe/Paris docker compose build
```

## 配置任务

接下来即可执行 `docker exec -it tg-signer bash` 进入容器进行登录和配置任务操作，见 [README.md](/README.md)。
