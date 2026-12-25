#!/usr/bin/env python3
"""装完屏 Emby 管理员密码排版（仓库主人 12/25：「你这个密码为什么要把它挤到下面去，
那个提示应该写在密码的后面呀，密码原文应该跟上面那个帐号一样用高亮的」）。

钉住：用户名 / 密码两行对齐、都 CYAN BOLD 高亮；提示语单独一行在密码下面
（手定 =「你刚才定的用户名和密码…」，随机 =「随机生成的用户名和密码…」）；
装完屏和「7 设置 → 1 → 1 自动生成」建账号成功那屏同款，不再有顶格单独 print 密码原文。"""
import importlib.util, os, sys, io, re, contextlib, unicodedata
width = lambda t: sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in t)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("ms", os.path.join(ROOT, "media-stack.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
SRC = open(os.path.join(ROOT, "media-stack.py"), encoding="utf-8").read()
plain = lambda t: re.sub(r"\033\[[0-9;]*m", "", t)

def render(made):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m._print_emby_admin("exampleuser", "ExamplePass123", made)
    return buf.getvalue()

for made, hint in ((False, "你刚才定的用户名和密码，以后在「2 使用信息」里看"),
                   (True, "随机生成的用户名和密码，以后在「2 使用信息」里看")):
    raw = render(made)
    lines = plain(raw).rstrip("\n").split("\n")
    tag = "随机" if made else "手定"
    check(f"{tag}：三行（用户名 / 密码 / 提示）", len(lines) == 3)
    check(f"{tag}：用户名密码同列对齐（按中文显示宽度）",
          len(lines) == 3 and width(lines[0][:lines[0].index("exampleuser")])
          == width(lines[1][:lines[1].index("ExamplePass123")]))
    check(f"{tag}：密码原文 CYAN BOLD 高亮",
          f"{m.CYAN}{m.BOLD}ExamplePass123{m.RST}" in raw)
    check(f"{tag}：提示语单独一行在密码下面", len(lines) == 3 and lines[2].strip() == hint)

check("装完屏不再顶格单独 print 密码原文", 'print(cfg["emby_pass"])' not in SRC)
check("自动生成那屏不再顶格单独 print 密码原文", "\n            print(pw)\n" not in SRC)
check("两处都走同一个排版 helper", SRC.count("_print_emby_admin(") >= 3)  # 定义 + 两处调用
check("media-stack 版本 1.5.440 起", tuple(map(int, m.SCRIPT_VERSION.split("."))) >= (1, 5, 440))

print("\nALL PASS" if not bad else f"\nFAIL {bad}"); sys.exit(1 if bad else 0)
