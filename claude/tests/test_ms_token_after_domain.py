#!/usr/bin/env python3
"""第一次装：域名 → Cloudflare 令牌 → 统一账号密码（仓库主人 12/24：「填域名之后下一步就应该
拿令牌，而且操作步骤指示要写清楚」；12/25 确认令牌放账号密码前面）。

原来令牌那一问在 nginx 块里、统一账号之后，顺序是域名 → 账号 → 令牌。
钉住：
  一、simple + 有域名：域名归一后立刻问令牌，排在统一账号前面
  二、simple 没域名：不问令牌（提前那问带 has_domain 条件）
  三、已装重跑（not simple）：令牌照旧在「要自动配 nginx」答完之后问，答否不问
  四、提前拿的令牌不被后面的初始化冲掉、不重复问；证书路径兜底仍在 nginx 块"""
import importlib.util, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("ms", os.path.join(ROOT, "media-stack.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
SRC = open(os.path.join(ROOT, "media-stack.py"), encoding="utf-8").read()
main = SRC[SRC.index("\ndef main():"):SRC.index("\ndef mediawarp_conf_path")]

print("一、第一次装：域名 → 令牌 → 统一账号")
i_has = main.index('cfg["has_domain"] = bool(cfg["domain"])')
i_early = main.find('if simple and cfg["has_domain"]:')
i_tok_early = main.find("ask_cf_token(", i_early) if i_early >= 0 else -1
i_uni = main.index("_ask_unified_account(")
check("域名归一后立刻问令牌（simple + 有域名才问）", 0 <= i_has < i_early < i_tok_early)
check("令牌排在统一账号前面", 0 <= i_tok_early < i_uni)
check("令牌问的是归一后的根域名", 'ask_cf_token(cfg["domain"])' in main[i_early:i_uni] if i_early >= 0 else False)

print("二、没域名不问令牌")
check("提前那问带 has_domain 条件（没域名/没 nginx 跳过）", i_early >= 0)

print("三、已装重跑照旧")
i_ngx_q = main.index('write_nginx = q_yn("要自动配好 nginx')
i_tok_late = main.find("ask_cf_token(", i_ngx_q)
check("重跑的令牌问在「要自动配 nginx」之后（答否就不问）",
      i_ngx_q < i_tok_late and "if not simple:" in main[i_ngx_q:i_tok_late])
check("重跑不提前问令牌（提前那问只认 simple）", i_early >= 0 and "if simple" in main[i_early:i_early + 40])

print("四、不冲掉、不重问")
check("cf_token 只初始化一次、且在提前问之前",
      main.count('cf_token = ""') == 1 and 0 <= main.index('cf_token = ""') < i_tok_early)
check("安装流程里令牌只问两处（simple 提前 / 重跑 nginx 块）", main.count("ask_cf_token(") == 2)
i_crt = main.index('ask("证书 fullchain 路径"')
check("证书路径兜底仍在 nginx 块、令牌之后", i_tok_late < i_crt)

print("五、换域名流程不动")
chg = SRC[SRC.index("def emby_domain_menu"):SRC.index("def emby_domain_apply")]
check("换域名：新域名问完才问令牌", chg.index('ask("新域名') < chg.index("ask_cf_token("))

print("六、版本号")
check("media-stack 1.5.439 起", tuple(map(int, m.SCRIPT_VERSION.split("."))) >= (1, 5, 439))
print("\nALL PASS" if not bad else f"\nFAIL {bad}"); sys.exit(1 if bad else 0)
