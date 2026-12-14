#!/usr/bin/env python3
"""nginx 前置 WS location 的长连接超时（2026-12-14 仓库主人确认补上）：
grpc/xhttp 块写了 grpc_read_timeout/grpc_send_timeout 1h，WS 块漏写，
proxy_read_timeout 默认 60 秒，空闲的 WS 长连接会被 nginx 掐断重连。
钉住：WS 块带 proxy_read_timeout 1h + proxy_send_timeout 1h，
非 WebSocket 请求回 404 的伪装守卫不动，grpc 块不被误伤。
"""
import os, sys, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
xy = importlib.util.module_from_spec(spec); spec.loader.exec_module(xy)

xy.NGINX_WS = [
    {"path": "/ws-test", "port": 12345},
    {"path": "/grpc-test", "port": 12346, "kind": "grpc"},
]
out = xy._nginx_ws_locations()
ws_block = out.split("/grpc-test")[0]

check("WS 块有 proxy_read_timeout 1h", "proxy_read_timeout 1h;" in ws_block)
check("WS 块有 proxy_send_timeout 1h", "proxy_send_timeout 1h;" in ws_block)
check("WS 块伪装守卫还在（非升级请求 404）",
      'if ($http_upgrade !~* "^websocket$") { return 404; }' in ws_block)
check("WS 块反代目标不变", "proxy_pass http://127.0.0.1:12345;" in ws_block)
check("grpc 块超时不被误伤",
      "grpc_read_timeout 1h;" in out and "grpc_send_timeout 1h;" in out)

print("ALL PASS" if bad == 0 else f"FAILURES: {bad}")
sys.exit(1 if bad else 0)
