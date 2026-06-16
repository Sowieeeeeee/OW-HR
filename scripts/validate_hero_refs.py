#!/usr/bin/env python3
"""
交叉校验脚本：验证 heroes.json / counters 数据 / synonyms 中的 hero ID 引用完整性。
用法：py scripts/validate_hero_refs.py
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
    errors = []
    warnings = []

    # ── 1. 加载所有数据 ──────────────────────────────────
    print("=" * 60)
    print("🔍 OW-HR 英雄数据交叉校验")
    print("=" * 60)

    heroes_dir = load_json("heroes.json")["heroes"]
    counters_data = load_json("skill/ow_data/heroes.json")["counters"]
    synonyms = load_json("skill/ow_data/synonyms.json")

    # 构建有效 ID 集合
    dir_ids = set()
    for role in ["tank", "damage", "support"]:
        for h in heroes_dir[role]:
            dir_ids.add(h["id"])
    print(f"\n📋 heroes.json 目录: {len(dir_ids)} 位英雄")

    counter_ids = set(k for k in counters_data if k not in ("description", "systems"))
    print(f"📋 skill/ow_data/heroes.json: {len(counter_ids)} 位英雄")

    # ── 2. 交叉校验两个 heroes.json 的 ID 是否一致 ────────
    print(f"\n── 一致性检查 ──")
    only_in_dir = dir_ids - counter_ids
    only_in_counter = counter_ids - dir_ids
    if only_in_dir:
        for hid in only_in_dir:
            errors.append(f"仅在 heroes.json 中存在，不在 skill/ow_data/heroes.json: {hid}")
    if only_in_counter:
        for hid in only_in_counter:
            errors.append(f"仅在 skill/ow_data/heroes.json 中存在，不在 heroes.json: {hid}")
    if not only_in_dir and not only_in_counter:
        print("  ✅ 两个文件的英雄 ID 完全一致")
    else:
        print(f"  ❌ 不一致: 仅目录={only_in_dir}, 仅counter={only_in_counter}")

    # ── 3. 校验 counters / countered_by / counter_reason 引用 ──
    print(f"\n── 引用完整性检查 ──")
    total_refs = 0
    bad_refs = 0

    for hid, hero in counters_data.items():
        if hid in ("description", "systems"):
            continue

        # counters 数组
        for target in hero.get("counters", []):
            total_refs += 1
            if target not in counter_ids:
                errors.append(f"[{hid}].counters → '{target}' 不存在")
                bad_refs += 1

        # countered_by (tank/damage/support)
        for role in ["tank", "damage", "support"]:
            for target in hero.get("countered_by", {}).get(role, []):
                total_refs += 1
                if target not in counter_ids:
                    errors.append(f"[{hid}].countered_by.{role} → '{target}' 不存在")
                    bad_refs += 1

        # counter_reason 的 key
        for reason_key in hero.get("counter_reason", {}):
            # 可能是复合 key 如 "cassidy/ashe"
            for single_id in reason_key.split("/"):
                total_refs += 1
                if single_id not in counter_ids:
                    errors.append(f"[{hid}].counter_reason key → '{single_id}' (from '{reason_key}') 不存在")
                    bad_refs += 1

    if bad_refs == 0:
        print(f"  ✅ 所有 {total_refs} 条引用均有效")
    else:
        print(f"  ❌ {bad_refs}/{total_refs} 条引用无效")

    # ── 4. 校验 synonyms 的 value 指向有效 ID ──
    print(f"\n── 同义词检查 ──")
    synonym_entries = 0
    bad_synonyms = 0
    for key, value in synonyms.items():
        if key.startswith("_"):
            continue
        synonym_entries += 1
        if value not in counter_ids:
            errors.append(f"synonyms['{key}'] → '{value}' 不是有效 hero ID")
            bad_synonyms += 1
    if bad_synonyms == 0:
        print(f"  ✅ 所有 {synonym_entries} 条同义词映射到有效 ID")
    else:
        print(f"  ❌ {bad_synonyms}/{synonym_entries} 条同义词映射无效")

    # ── 5. 校验角色分布 ──
    print(f"\n── 角色分布 ──")
    role_counts = {}
    for role in ["tank", "damage", "support"]:
        role_counts[role] = len(heroes_dir[role])
        ids = [h["id"] for h in heroes_dir[role]]
        print(f"  {role}: {role_counts[role]} 位 — {', '.join(ids)}")
    total = sum(role_counts.values())
    print(f"  Total: {total}")

    # ── 6. 校验每位英雄的数据完整性 ──
    print(f"\n── 数据完整性检查 ──")
    incomplete = []
    for hid in sorted(counter_ids):
        hero = counters_data[hid]
        issues = []
        if not hero.get("name_cn"):
            issues.append("缺少 name_cn")
        if not hero.get("name_en"):
            issues.append("缺少 name_en")
        if not hero.get("counters"):
            issues.append("counters 为空")
        cby = hero.get("countered_by", {})
        all_cby = cby.get("tank", []) + cby.get("damage", []) + cby.get("support", [])
        if not all_cby:
            issues.append("countered_by 全为空")
        if issues:
            incomplete.append((hid, issues))
            for issue in issues:
                warnings.append(f"[{hid}] {issue}")

    if incomplete:
        print(f"  ⚠️  {len(incomplete)} 位英雄数据不完整:")
        for hid, issues in incomplete:
            print(f"     - {hid}: {', '.join(issues)}")
    else:
        print("  ✅ 所有英雄数据完整")

    # ── 7. 输出报告 ──
    print(f"\n{'=' * 60}")
    print("📊 校验报告")
    print(f"{'=' * 60}")
    print(f"  英雄总数:      {total}")
    print(f"  引用总数:      {total_refs}")
    print(f"  同义词条目:    {synonym_entries}")
    print(f"  错误:          {len(errors)}")
    print(f"  警告:          {len(warnings)}")

    if errors:
        print(f"\n❌ 发现 {len(errors)} 个错误:")
        for e in errors:
            print(f"   • {e}")

    if warnings:
        print(f"\n⚠️  发现 {len(warnings)} 个警告:")
        for w in warnings:
            print(f"   • {w}")

    if errors:
        print(f"\n🔴 校验失败！请修复以上错误。")
        return 1
    elif warnings:
        print(f"\n🟡 校验通过，但有警告需要关注。")
        return 0
    else:
        print(f"\n🟢 全部通过！所有引用完整、数据一致。")
        return 0


if __name__ == "__main__":
    sys.exit(main())
