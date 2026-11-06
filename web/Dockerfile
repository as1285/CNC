# 小屏网页：Node 联调 + 同镜像内 Python 调 AWS IoT（云端版本 / 推送 OTA）
# 构建上下文须是仓库根目录：docker compose -f web/docker-compose.yml build
ARG NODE_IMAGE=node:20-bookworm-slim
FROM ${NODE_IMAGE}

RUN apt-get update \
  && apt-get install -y --no-install-recommends python3 python3-pip ca-certificates \
  && rm -rf /var/lib/apt/lists/* \
  && pip3 install --break-system-packages --no-cache-dir "boto3>=1.34.0"

WORKDIR /app

COPY web/package.json web/package-lock.json ./web/
WORKDIR /app/web
RUN npm ci --omit=dev

COPY web/ ./
COPY core/__init__.py core/iot_shadow_bridge.py core/iot_shadow_query.py core/iot_ota_bridge.py core/iot_ota_push.py /app/core/
RUN python3 -c "import sys,boto3; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" \
  && mkdir -p /app/web/log /app/config /data/log

ENV NODE_ENV=production \
  CNC_REPO_ROOT=/app \
  CNC_PYTHON=python3 \
  LISTEN_HOST=0.0.0.0 \
  LISTEN_PORT=8787 \
  LOG_DIR=/data/log \
  MYSQL_HOST=mysql \
  MYSQL_PORT=3306 \
  MYSQL_USER=cnc \
  MYSQL_PASSWORD=cnc_pass \
  MYSQL_DATABASE=cnc_screen

EXPOSE 8787
VOLUME ["/data/log", "/app/config"]

HEALTHCHECK --interval=15s --timeout=3s --start-period=15s --retries=5 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:'+(process.env.LISTEN_PORT||8787)+'/api/meta').then((r)=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]

CMD ["node", "src/server.js"]
