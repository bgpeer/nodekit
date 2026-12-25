#!/usr/bin/env python3
"""第一次安装账号只填一次（仓库主人 12/25：「刚开始安装的时候只填一次帐号和密码然后直接映射三份
帐号密码设成一样，想三个一个一个的改成不同的要么在软件里面改，要么在这个VPS设置里面改，
避免填三次帐号密码麻烦」）。

钉住：
  一、统一账号只问一遍：回车默认 admin、密码留空随机；非法用户名/密码说清规则重问；邮箱形用户名合法
  二、映射三份相等：Emby / OpenList（ol_user_want）/ 浏览器弹框；没域名时弹框值也填统一组（不启用）
  三、simple 但已有 Emby API Key：Emby 不问不改，统一组只映射 OpenList + 弹框，标题不提 Emby
  四、已装重跑（not simple）：不出现统一账号问，三组照旧沿用/分别问
  五、随机密码满足 OpenList 密码规则，且 emby_pass_made 标对（装完屏上/使用信息里看得到）"""
import importlib.util, os, sys, io, contextlib
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("ms", os.path.join(ROOT, "media-stack.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
SRC = open(os.path.join(ROOT, "media-stack.py"), encoding="utf-8").read()
main = SRC[SRC.index("\ndef main():"):SRC.index("\ndef mediawarp_conf_path")]

def drive(answers, **kw):
    """按顺序喂答案给 _ask_unified_account，返回 (结果, 问过的问题, 屏上输出, 警告)。"""
    it = iter(answers); asked, warned = [], []
    def fake_ask(prompt, default=""):
        asked.append(prompt)
        v = next(it)
        return v if v else default
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        r = m._ask_unified_account(ask_fn=fake_ask, warn_fn=warned.append, **kw)
    return r, asked, buf.getvalue(), warned

print("一、只问一遍")
(user, pw, made), asked, out, _ = drive(["boss", "unified-test-pw"])
check("手填：只问用户名、密码两问", len(asked) == 2 and "统一用户名" in asked[0] and "统一密码" in asked[1])
check("手填：原样返回，made=False", (user, pw, made) == ("boss", "unified-test-pw", False))
check("标题说清三份共用 + 装完可分别改", "统一账号" in out and "Emby" in out and "OpenList" in out
      and "网页入口" in out and "7 设置 → 11/12/13" in out)
(user, pw, made), asked, out, _ = drive(["", ""])
check("回车到底：用户名 admin、密码随机生成", user == "admin" and made and len(pw) == 16)
check("随机密码满足 OpenList 密码规则（映射过去合法）", bool(m.OL_PASS_RE.fullmatch(pw)))
(user, pw, made), asked, out, warned = drive(["1bad", "guest", "boss" + "@" + "home" + ".example", "short", "-bad-start-pw", "unified-test-pw"])
check("非法用户名（数字开头 / guest）重问，邮箱形用户名通过", user == "boss" + "@" + "home" + ".example" and len(warned) >= 2)
check("非法密码（太短 / - 开头）重问", pw == "unified-test-pw" and not made)

print("二、映射三份")
cfg = {"emby_user": "", "emby_pass": "", "emby_pass_made": False,
       "ol_user": "admin", "ol_user_want": "admin", "ol_pass": "old-random",
       "ba_user": "media", "ba_pass": "old-random"}
m._apply_unified_account(cfg, "boss", "unified-test-pw", False)
check("三份用户名密码全等于统一组",
      cfg["emby_user"] == cfg["ol_user_want"] == cfg["ba_user"] == "boss"
      and cfg["emby_pass"] == cfg["ol_pass"] == cfg["ba_pass"] == "unified-test-pw")
check("ol_user（配置先照它写、起来后改名）不动，改名逻辑照旧", cfg["ol_user"] == "admin")
cfg2 = dict(cfg, emby_user="", emby_pass="", ol_user="renamed", ol_user_want="renamed")
m._apply_unified_account(cfg2, "admin", "randpwrandpw1234", True, include_emby=False)
check("已有 API Key：Emby 不映射，只映射 OpenList + 弹框",
      cfg2["emby_user"] == "" and cfg2["emby_pass"] == "" and not cfg2["emby_pass_made"]
      and cfg2["ol_user_want"] == cfg2["ba_user"] == "admin"
      and cfg2["ol_pass"] == cfg2["ba_pass"] == "randpwrandpw1234")
check("OpenList 库残留改过的名字：ol_user 保留旧名供登录后改名，不锁死", cfg2["ol_user"] == "renamed")
(user, pw, made), asked, out, _ = drive(["boss", "unified-test-pw"], include_emby=False)
check("已有 API Key：标题不提 Emby", "Emby" not in out and "OpenList" in out)
(user, pw, made), asked, out, _ = drive(["boss", "unified-test-pw"], has_domain=False)
check("没域名：标题只提 Emby + OpenList，不提网页入口", "Emby" in out and "OpenList" in out and "网页入口" not in out)

print("三、安装流程接线")
check("simple 走统一账号问，映射进 cfg", "_ask_unified_account(" in main and "_apply_unified_account(" in main)
check("simple 不再单独问 OpenList / 网页入口账号（那两问从安装流程里没了）",
      'ask("OpenList 用户名"' not in main and "网页入口用户名" not in main
      and "▸ OpenList 账号" not in main and "▸ 网页入口账号" not in main)
check("已装重跑不出现统一账号、旧问法保留（Emby 回车不建 / 登录用户名）",
      'ask("Emby 用户名（回车＝不建，装完自己去网页设）", "")' in main
      and '"登录用户名"' in main and '"登录密码（留空则随机生成）"' in main)
check("已有 API Key 沿用那一问保留", 'ask("Emby API Key（回车＝沿用现在的）", _k_old)' in main)

print("四、版本号")
check("media-stack 1.5.438 起", tuple(map(int, m.SCRIPT_VERSION.split("."))) >= (1, 5, 438))
print("\nALL PASS" if not bad else f"\nFAIL {bad}"); sys.exit(1 if bad else 0)
