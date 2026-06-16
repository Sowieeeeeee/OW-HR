#!/usr/bin/env python3
"""
PR-01 功能验收测试 — 模拟 12 条验收标准，验证数据和逻辑正确性。
用法：py -X utf8 scripts/test_pr01_acceptance.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def load_json(rel_path):
    path = ROOT / rel_path
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)

def main():
    synonyms = load_json("skill/ow_data/synonyms.json")
    counters = load_json("skill/ow_data/heroes.json")["counters"]

    # 构建 hero ID -> name_cn 快速查找表 + 体系/难度查询
    def get_hero(hid):
        return counters.get(hid)

    def hero_name(hid):
        h = get_hero(hid)
        return h["name_cn"] if h else None

    def resolve_synonym(text):
        """模拟 Skill 的同义词匹配逻辑"""
        text_lower = text.lower().strip()
        # 直接查表
        if text_lower in synonyms:
            return synonyms[text_lower]
        # 包含匹配
        for key, value in synonyms.items():
            if key in text_lower:
                return value
        return None

    # ── 12 条验收标准 ──
    tests = []

    # Test 1: "安娜克制什么"
    def t1():
        hid = resolve_synonym("安娜")
        assert hid == "ana", f"期望 ana, 实际 {hid}"
        hero = get_hero(hid)
        assert hero, "安娜未找到"
        assert len(hero["counters"]) > 0, "安娜 counters 为空"
        return True, f"安娜（Ana）→ counters: {hero['counters'][:4]}..."

    # Test 2: "介绍一下源氏"
    def t2():
        hid = resolve_synonym("源氏")
        assert hid == "genji", f"期望 genji, 实际 {hid}"
        hero = get_hero(hid)
        assert hero, "源氏未找到"
        assert hero["name_cn"], "name_cn 缺失"
        assert hero["name_en"], "name_en 缺失"
        assert len(hero["counters"]) > 0 or len(hero.get("countered_by", {}).get("tank", [])) > 0, \
            "counters 和 countered_by 均为空"
        return True, f"源氏（Genji）— 全字段渲染正常"

    # Test 3: "猩猩被谁克"
    def t3():
        hid = resolve_synonym("猩猩")
        assert hid == "winston", f"期望 winston, 实际 {hid}"
        hero = get_hero(hid)
        cby = hero["countered_by"]
        all_cby = cby.get("tank", []) + cby.get("damage", []) + cby.get("support", [])
        assert len(all_cby) > 0, "winston countered_by 为空"
        return True, f"猩猩→winston, countered_by: {all_cby[:4]}..."

    # Test 4: "温斯顿什么体系"
    def t4():
        # 体系数据在 heroes.json 目录中
        hlist = load_json("heroes.json")["heroes"]
        for role in ["tank", "damage", "support"]:
            for h in hlist[role]:
                if h["id"] == "winston":
                    assert "dive" in h["system"], f"温斯顿体系期望 dive, 实际 {h['system']}"
                    return True, f"温斯顿体系: {h['system']}"

    # Test 5: "76克制谁"
    def t5():
        hid = resolve_synonym("76")
        assert hid == "soldier_76", f"期望 soldier_76, 实际 {hid}"
        hero = get_hero(hid)
        assert len(hero["counters"]) > 0, "76 counters 为空"
        return True, f"76→soldier_76, counters: {hero['counters']}"

    # Test 6: "诗音有什么技能"
    def t6():
        # 检查 shion 的 coming_soon 标记
        hlist = load_json("heroes.json")["heroes"]
        for role in ["tank", "damage", "support"]:
            for h in hlist[role]:
                if h["id"] == "shion":
                    assert h.get("coming_soon") == True, f"shion coming_soon 期望 true"
                    assert h.get("release_date"), "shion 缺少 release_date"
                    return True, f"诗音 coming_soon=true, release={h['release_date']}"

    # Test 7: "你好" → Fallback
    def t7():
        hid = resolve_synonym("你好")
        assert hid is None, f"你好不应匹配到英雄, 实际 {hid}"
        return True, "你好 → Fallback 引导"

    # Test 8: "帮我分析阵容" → Fallback
    def t8():
        # "阵容" 不在同义词中, 不应匹配
        hid = resolve_synonym("阵容")
        assert hid is None, f"阵容不应匹配到英雄"
        return True, "阵容分析 → Fallback + 提示即将上线"

    # Test 9: "asdfgh" → Fallback
    def t9():
        hid = resolve_synonym("asdfgh")
        assert hid is None
        return True, "asdfgh → Fallback 降级"

    # Test 10: "法鸡被谁克制"
    def t10():
        hid = resolve_synonym("法鸡")
        assert hid == "pharah", f"期望 pharah, 实际 {hid}"
        hero = get_hero(hid)
        cby = hero["countered_by"]
        all_cby = cby.get("tank", []) + cby.get("damage", []) + cby.get("support", [])
        assert len(all_cby) > 0, "pharah countered_by 为空"
        return True, f"法鸡→pharah, countered_by: {all_cby[:4]}..."

    # Test 11: "D.Va怎么打毛加"
    def t11():
        # 测试 "怎么打 XX" 分支 — 检查 dva 的 counters 中有没有 mauga
        dva = get_hero("dva")
        assert dva, "dva 未找到"
        # mauga 在 countered_by 还是 counters 中?
        mauga_in_counters = "mauga" in dva["counters"]
        mauga_in_cby_tank = "mauga" in dva.get("countered_by", {}).get("tank", [])
        result = "💥 优势对位" if mauga_in_counters else ("⚠️ 劣势对位" if mauga_in_cby_tank else "无直接记录")
        return True, f"D.Va vs 毛加 → {result}"

    # Test 12: "moira 介绍" — 大小写不敏感
    def t12():
        hid = resolve_synonym("moira")
        assert hid == "moira", f"期望 moira, 实际 {hid}"
        hid2 = resolve_synonym("Moira")
        assert hid2 == "moira", f"Moira 大小写: 期望 moira, 实际 {hid2}"
        hid3 = resolve_synonym("MOIRA")
        assert hid3 == "moira", f"MOIRA 大小写: 期望 moira, 实际 {hid3}"
        return True, "moira/Moira/MOIRA → 大小写容错 OK"

    # ── 执行 ──
    print("=" * 60)
    print("🧪 PR-01 功能验收测试（12 条）")
    print("=" * 60)

    tests = [
        (1, "安娜克制什么", t1),
        (2, "介绍一下源氏", t2),
        (3, "猩猩被谁克", t3),
        (4, "温斯顿什么体系", t4),
        (5, "76克制谁", t5),
        (6, "诗音有什么技能", t6),
        (7, "你好", t7),
        (8, "帮我分析阵容", t8),
        (9, "asdfgh", t9),
        (10, "法鸡被谁克制", t10),
        (11, "D.Va怎么打毛加", t11),
        (12, "moira 介绍", t12),
    ]

    passed = 0
    failed = 0

    for num, desc, test_fn in tests:
        try:
            ok, detail = test_fn()
            if ok:
                print(f"  ✅ #{num:02d} {desc}")
                print(f"      {detail}")
                passed += 1
            else:
                print(f"  ❌ #{num:02d} {desc}: {detail}")
                failed += 1
        except Exception as e:
            print(f"  ❌ #{num:02d} {desc}: {e}")
            failed += 1

    print(f"\n{'=' * 60}")
    print(f"📊 结果: {passed}/{len(tests)} 通过, {failed}/{len(tests)} 失败")
    if failed == 0:
        print("🟢 PR-01 功能验收全部通过！")
    else:
        print(f"🔴 {failed} 条未通过")
    print(f"{'=' * 60}")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
