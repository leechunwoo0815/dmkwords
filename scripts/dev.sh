#!/usr/bin/env bash
# scripts/dev.sh — DmkWords 开发环境一键启动
# 用法：
#   bash scripts/dev.sh          # 启动全部（MySQL + 后端 + 管理端前端）
#   bash scripts/dev.sh stop     # 停止
#   bash scripts/dev.sh status   # 查看状态
set -uo pipefail
cd "$(dirname "$0")/.."

LOG_DIR=".dev-logs"
mkdir -p "$LOG_DIR"

BACKEND_PID_FILE="$LOG_DIR/backend.pid"
FRONTEND_PID_FILE="$LOG_DIR/frontend.pid"
BACKEND_URL="http://localhost:8002/health"
FRONTEND_URL="http://localhost:5173"

# 停进程的"等待语义"（复审 N1）：SIGTERM 后必须**等它真退**，否则 restart 会打到旧进程上
# 或者撞"端口被占用"。实现与等待时长见 scripts/lib/process_stop.sh。
# shellcheck source=scripts/lib/process_stop.sh
. "$(cd "$(dirname "$0")" && pwd)/lib/process_stop.sh"

is_running() { [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }

# R11-e S1（2026-10-26）：就绪探测统一带重试。原先后端/前端在"已在运行"分支只有**单次**
# `curl -m 3`，进程刚起/刚重启时偶发超时 → 门禁收尾的"现场已自动恢复"误报失败。
wait_http() {
  local url="$1" tries="${2:-20}"
  for _ in $(seq 1 "$tries"); do
    curl -sf --noproxy '*' -m 3 "$url" > /dev/null && return 0
    sleep 1
  done
  return 1
}

wait_mysql() {
  echo "等待 MySQL 健康..."
  for _ in $(seq 1 30); do
    hstat=$(docker inspect --format='{{.State.Health.Status}}' dmkwords-mysql 2>/dev/null || true)
    [ "$hstat" = "healthy" ] && echo "MySQL healthy" && return 0
    sleep 2
  done
  echo "✗ MySQL 30 次探测未健康，请查看: docker logs dmkwords-mysql"
  return 1
}

start() {
  echo "===== [1/4] MySQL（OrbStack 容器） ====="
  docker compose up -d mysql
  wait_mysql || exit 1

  echo "===== [2/4] 数据库迁移 + 种子（幂等） ====="
  .venv/bin/alembic upgrade head || exit 1
  # P3 门禁族（2026-10-22 第一百一十四批）：seed 失败**必须让 dev.sh 失败退出**——
  # 原先 `set -uo pipefail` 无 `-e`、四支 seed 裸跑，失败被吞；而 gate.sh 只认
  # `dev.sh restart` 的退出码，于是"现场已自动恢复 ✓"照印、库里却是空的
  # （docs/19 §恢复核验 记录过这个失败模式，靠人工核验兜底）。
  .venv/bin/python -m backend.seeds.seed_admin || { echo "✗ seed_admin 失败"; exit 1; }
  .venv/bin/python -m backend.seeds.seed_configs || { echo "✗ seed_configs 失败"; exit 1; }
  # 演示数据双 seed（幂等；behave/gate 清业务表后一键恢复演示动线）——
  # 用户指定标准动作（2026-09-04）：seed_demo_library（35 本+绘本封面+音频+5 题）
  # + seed_wm11_demo（演示家庭/订单/待办四态）
  .venv/bin/python scripts/seed_demo_library.py | tail -1 || { echo "✗ seed_demo_library 失败"; exit 1; }
  .venv/bin/python -m scripts.seed_wm11_demo | tail -1 || { echo "✗ seed_wm11_demo 失败"; exit 1; }

  echo "===== [3/4] 后端 API（:8002） ====="
  # 端口防呆：8002 被"非 pid 文件管理"的进程占用时，新进程会绑定失败退出，
  # 而健康检查会打到旧进程上假装 OK（假绿）——必须先暴露出来
  if [ ! -s "$BACKEND_PID_FILE" ] || ! is_running "$BACKEND_PID_FILE"; then
    # **只认 LISTEN 套接字**（2026-11-29）：原先是 `lsof -ti :8002`，它连**客户端**的
    # ESTABLISHED 连接一起列出来——本机管理端/小程序调试工具/编辑器只要开着到 8002 的
    # 连接，就会被误判成"端口被别的进程占用"，于是 dev.sh 拒绝启动、门禁尾部的自动恢复
    # 直接 FAIL（实测：占位进程是 ZCode 自己的网络服务，根本没有监听者）。
    port_pid=$(lsof -ti tcp:8002 -sTCP:LISTEN 2>/dev/null | head -1)
    if [ -n "$port_pid" ]; then
      echo "✗ 端口 8002 被进程 ${port_pid} 占用（不是 dev.sh 管理的后端，代码可能是旧的）"
      echo "  这会导致新代码不生效、接口 404。处理方式："
      echo "    kill ${port_pid} && bash scripts/dev.sh start"
      exit 1
    fi
  fi
  if is_running "$BACKEND_PID_FILE"; then
    echo "⚠ 后端已在运行（pid $(cat "$BACKEND_PID_FILE")）——运行的是启动时的代码，不会自动加载新提交"
    echo "  拉取/修改过代码后请执行: bash scripts/dev.sh restart"
  else
    nohup .venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8002 \
      --timeout-graceful-shutdown 5 > "$LOG_DIR/backend.log" 2>&1 < /dev/null &
    echo $! > "$BACKEND_PID_FILE"
    for _ in $(seq 1 20); do
      # --noproxy：本机探测绕过系统代理（http_proxy 会把 localhost 探测打到 7890 代理上，返回 502 假崩）
  curl -sf --noproxy '*' -m 3 "$BACKEND_URL" > /dev/null && break
      sleep 1
    done
    # 真机 iOS 媒体（image/audio）拦 http——提供本地 https 端口（certs/ 存在时起 8443）
    if [ -f certs/server.crt ] && [ -f certs/server.key ]; then
      if lsof -ti :8443 >/dev/null 2>&1; then
        echo "  https 后端已在 :8443"
      else
        # P1-F10：8443 是 8002 的媒体镜像进程——双进程各自跑 APScheduler 会任务双执行
        # （TaskRunLog 同任务同秒双条），禁掉镜像进程的调度器
        SCHEDULER_ENABLED=false nohup .venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8443 --timeout-graceful-shutdown 5 \
          --ssl-certfile certs/server.crt --ssl-keyfile certs/server.key \
          > "$LOG_DIR/backend-https.log" 2>&1 < /dev/null &
        echo $! > "${BACKEND_PID_FILE}.https"
        echo "  https 后端已起 :8443（真机媒体用）"
      fi
    fi
  fi
  wait_http "$BACKEND_URL" 20 && echo "后端 OK: $BACKEND_URL" || { echo "✗ 后端未就绪，查看 $LOG_DIR/backend.log"; exit 1; }

  echo "===== [4/4] 管理端前端（:5173） ====="
  if is_running "$FRONTEND_PID_FILE"; then
    echo "前端已在运行（pid $(cat "$FRONTEND_PID_FILE")）"
  else
    (cd admin-web && [ -d node_modules ] || pnpm install --silent)
    nohup pnpm --dir admin-web dev > "$LOG_DIR/frontend.log" 2>&1 < /dev/null &
    echo $! > "$FRONTEND_PID_FILE"
    for _ in $(seq 1 30); do
      curl -sf --noproxy '*' -m 3 "$FRONTEND_URL" > /dev/null && break
      sleep 1
    done
  fi
  wait_http "$FRONTEND_URL" 30 && echo "前端 OK: $FRONTEND_URL" || { echo "✗ 前端未就绪，查看 $LOG_DIR/frontend.log"; exit 1; }

  echo ""
  echo "============================================"
  echo "  DmkWords 开发环境就绪"
  echo "  管理后台:   http://localhost:5173"
  echo "  后端 API:   http://localhost:8002/health"
  echo "  测试账号:   admin / dmkwords-dev-only（超管）"
  echo "              staff01 / dmkwords-dev-only（运营专员）"
  echo "  日志:       $LOG_DIR/  |  停止: bash scripts/dev.sh stop"
  echo "============================================"
}

stop() {
  local pids=() ports=()
  for pid_file in "$BACKEND_PID_FILE" "$BACKEND_PID_FILE.https" "$FRONTEND_PID_FILE"; do
    if is_running "$pid_file"; then
      pid=$(cat "$pid_file")
      # 先杀子进程（vite 会 spawn），再对本进程走"等它真退"的流程
      pkill -P "$pid" 2>/dev/null || true
      echo "停止 pid ${pid}（${pid_file}）..."
      stop_pid_gracefully "$pid" "${DEV_STOP_TIMEOUT:-10}" || {
        echo "  ✗ pid ${pid} 仍未退出，请手动 kill -9 ${pid}"
      }
      pids+=("$pid")
    fi
    rm -f "$pid_file"
  done

  # 复审 N1：**必须等端口释放**再返回——否则 restart 的 start() 会看到旧进程还占着 8002，
  # 要么报"端口被占用"，要么健康检查打到旧进程上假装 OK（check_demo_baseline 确定性假红）。
  for port in 8002 8443 5173; do
    if ! wait_port_free "$port" "${DEV_STOP_TIMEOUT:-10}"; then
      echo "  ⚠ 端口 ${port} 在 ${DEV_STOP_TIMEOUT:-10}s 内仍被占用：$(lsof -ti tcp:${port} -sTCP:LISTEN | tr '\n' ' ')"
    fi
  done

  if [ "${#pids[@]}" -gt 0 ]; then
    echo "已停止 ${#pids[@]} 个进程，端口已释放"
  fi
  echo "（MySQL 容器保持运行；如需停止: docker compose stop mysql）"
}

status() {
  echo "MySQL:  $(docker inspect --format='{{.State.Health.Status}}' dmkwords-mysql 2>/dev/null || echo 未运行)"
  if is_running "$BACKEND_PID_FILE"; then echo "后端:   运行中 (pid $(cat "$BACKEND_PID_FILE"))"; else echo "后端:   未运行"; fi
  if is_running "$FRONTEND_PID_FILE"; then echo "前端:   运行中 (pid $(cat "$FRONTEND_PID_FILE"))"; else echo "前端:   未运行"; fi
}

case "${1:-start}" in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  status) status ;;
  *) echo "用法: bash scripts/dev.sh [start|stop|restart|status]"; exit 1 ;;
esac
