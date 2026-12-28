#!/usr/bin/env python3
"""主菜单编号钉死（仓库主人 12/28：「把家宽落地机移到第 9 位」）：
家宽 22 → 9，原 9–21 依次后移一位，总数不变、相对顺序不变。
屏上印的编号、输入分发、README 目录、docs 文件名四处必须对齐，挪编号漏一处就红。
"""
import os, re, sys
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
xy = open(os.path.join(ROOT, "xy-installer.py"), encoding="utf-8").read()
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

mm = xy[xy.index("def main_menu():"):]
mm = mm[:mm.index("\n# ====", mm.index('c = _ask("请选择: ")'))]
printed = re.findall(r'print\("  (\d+)\. ([^"(]+)', mm)
nums = [int(n) for n, _ in printed]
check("主菜单 1–22 连续、无重复、总数 22 项（末尾 0 退出）", nums == list(range(1, 23)) + [0])
names = {int(n): t.strip() for n, t in printed}
check("9 是家宽落地机", names.get(9, "").startswith("家宽落地机"))
check("原 9–21 后移一位：10 CDN / 14 自建DNS / 19 虚拟组网 / 20 更新脚本 / 21 更新核心 / 22 卸载",
      names.get(10, "").startswith("CDN") and names.get(14, "").startswith("自建DNS")
      and names.get(19, "").startswith("虚拟组网") and names.get(20, "").startswith("更新脚本")
      and names.get(21, "").startswith("更新核心") and names.get(22, "") == "卸载")
disp = dict(re.findall(r'(?:if|elif) c == "(\d+)":\s*\n?\s*(?:if )?(\w+)\(', mm))
check("分发跟印字对齐：9 home_menu / 10 cdn_menu / 19 vnet_menu / 20 script_update_menu / 22 uninstall_all",
      disp.get("9") == "home_menu" and disp.get("10") == "cdn_menu"
      and disp.get("19") == "vnet_menu" and disp.get("20") == "script_update_menu"
      and disp.get("21") == "update_cores" and disp.get("22") == "uninstall_all")
check("隐藏键 t 还在", 'elif c in ("t", "T"): traffic_setup()' in mm)

readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
check("README 目录：9 家宽在 10 CDN 前面，链接指 docs/09-home-egress.md",
      0 <= readme.find("[9. 家宽落地机") < readme.find("[10. CDN")
      and "docs/09-home-egress.md" in readme and "docs/22-uninstall.md" in readme)
for doc in ("09-home-egress.md", "10-cdn.md", "14-dns.md", "19-vnet.md",
            "20-update-script.md", "22-uninstall.md"):
    check(f"docs/{doc} 在", os.path.exists(os.path.join(ROOT, "docs", doc)))
check("旧 docs 名没了（22-home-egress / 09-cdn / 21-uninstall）",
      not any(os.path.exists(os.path.join(ROOT, "docs", d))
              for d in ("22-home-egress.md", "09-cdn.md", "21-uninstall.md")))

print("\nALL PASS" if not bad else f"\nFAIL {bad}"); sys.exit(1 if bad else 0)
