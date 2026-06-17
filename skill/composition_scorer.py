"""阵容评分引擎：体系协同 + 克制覆盖 + 角色均衡 + 换人推荐。

作为 PR-04 的核心算法模块，可被 API Client 调用以预计算阵容分数，
然后由 Claude 基于结构化分数生成自然语言解释。

用法:
    from skill.composition_scorer import CompositionScorer
    scorer = CompositionScorer()
    result = scorer.analyze(my_team=["reinhardt","zarya","mei","reaper","moira"],
                            enemy_team=["winston","genji","tracer","ana","lucio"])
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# ── 项目路径 ────────────────────────────────────────────

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_HEROES_DIR = _PROJECT_ROOT / "heroes.json"
_COUNTERS_DATA = _PROJECT_ROOT / "skill" / "ow_data" / "heroes.json"
_SYNONYMS_DATA = _PROJECT_ROOT / "skill" / "ow_data" / "synonyms.json"


# ── 常量 ────────────────────────────────────────────────

SYSTEM_NAMES = {"dive": "放狗", "brawl": "地推", "poke": "长枪"}
ROLE_NAMES = {"tank": "坦克", "damage": "输出", "support": "支援"}
ROLE_ORDER = ["tank", "damage", "support"]

# 理想阵容分布（坦克/输出/支援）
IDEAL_DISTRIBUTION = {5: (1, 2, 2)}  # 1-2-2 for 5v5

# 体系克制关系
SYSTEM_COUNTERS = {
    "dive": "poke",     # 放狗 克 长枪
    "brawl": "dive",    # 地推 克 放狗
    "poke": "brawl",    # 长枪 克 地推
}


# ── 数据结构 ────────────────────────────────────────────

@dataclass
class HeroInfo:
    """统一的英雄信息。"""
    id: str
    name_cn: str
    name_en: str
    role: str          # tank/damage/support
    systems: list[str]  # dive/brawl/poke (1-2个)
    difficulty: int    # 1-3
    counters: list[str]           # 我克制谁（hero IDs）
    countered_by: list[str]       # 谁克制我（hero IDs）


@dataclass
class CompositionResult:
    """阵容分析结果。"""
    my_team: list[str]              # 我方英雄 ID 列表
    enemy_team: list[str]           # 敌方英雄 ID 列表

    # 角色分布
    my_roles: dict[str, int] = field(default_factory=lambda: {"tank": 0, "damage": 0, "support": 0})

    # 体系分布
    my_systems: dict[str, int] = field(default_factory=dict)  # {dive: 3, brawl: 2}
    enemy_systems: dict[str, int] = field(default_factory=dict)

    # 评分（0-100）
    synergy_score: float = 0.0       # 体系协同
    counter_score: float = 0.0       # 克制覆盖
    balance_score: float = 0.0       # 角色均衡
    overall_score: float = 0.0       # 综合分

    # 合规性
    is_valid_1_2_2: bool = False     # 是否符合 1-2-2 标准
    balance_issues: list[str] = field(default_factory=list)  # 角色分布问题描述

    # 详细分析
    uncountered_enemies: list[str] = field(default_factory=list)  # 未被克制的敌方
    unaddressed_threats: list[str] = field(default_factory=list)  # 敌方克制我方
    system_analysis: str = ""        # 体系分析文本
    swap_recommendations: list[dict] = field(default_factory=list)  # 换人推荐
    explanation: str = ""            # Claude 生成的自然语言解释（API 调用后填入）


class CompositionScorer:
    """阵容评分引擎。

    用法:
        scorer = CompositionScorer()
        result = scorer.analyze(
            my_team=["winston","genji","tracer","ana","lucio"],
            enemy_team=["reinhardt","zarya","mei","reaper","moira"],
        )
    """

    def __init__(self):
        self._heroes: dict[str, HeroInfo] = {}
        self._synonyms: dict[str, str] = {}
        self._load_data()

    # ── 公共 API ─────────────────────────────────────

    def analyze(self, my_team: list[str], enemy_team: Optional[list[str]] = None) -> CompositionResult:
        """分析阵容并返回结构化结果。

        Args:
            my_team: 我方英雄 ID 或名称列表。
            enemy_team: 敌方英雄 ID 或名称列表（可选；不提供则仅分析我方）。

        Returns:
            CompositionResult 包含所有评分和推荐。
        """
        # 解析英雄 ID
        my_ids = [self._resolve(h) for h in my_team]
        my_ids = [h for h in my_ids if h]  # 过滤无效

        enemy_ids = []
        if enemy_team:
            enemy_ids = [self._resolve(h) for h in enemy_team]
            enemy_ids = [h for h in enemy_ids if h]

        result = CompositionResult(my_team=my_ids, enemy_team=enemy_ids)

        # 1. 体系分布
        result.my_systems = self._count_systems(my_ids)
        if enemy_ids:
            result.enemy_systems = self._count_systems(enemy_ids)

        # 2. 体系协同评分
        result.synergy_score = self._score_synergy(my_ids)
        result.system_analysis = self._analyze_systems(my_ids, enemy_ids)

        # 3. 角色均衡评分 + 合规检查
        result.my_roles = self._count_roles(my_ids)
        result.balance_score, result.is_valid_1_2_2, result.balance_issues = \
            self._score_balance(my_ids)

        # 4. 克制覆盖评分（需要敌方阵容）
        if enemy_ids:
            result.counter_score = self._score_counter_coverage(my_ids, enemy_ids)
            result.uncountered_enemies = self._find_uncountered(my_ids, enemy_ids)
            result.unaddressed_threats = self._find_threats(my_ids, enemy_ids)
            result.swap_recommendations = self._recommend_swaps(
                my_ids, enemy_ids, result.balance_issues, result.my_roles
            )

        # 5. 综合评分
        result.overall_score = self._overall(result)

        return result

    def resolve_names(self, names: list[str]) -> list[str]:
        """批量解析英雄名称为标准 ID。"""
        return [self._resolve(n) for n in names if self._resolve(n)]

    def get_hero(self, hero_id: str) -> Optional[HeroInfo]:
        """获取英雄完整信息。"""
        return self._heroes.get(hero_id)

    def format_for_prompt(self, result: CompositionResult) -> str:
        """将评分结果格式化为注入 Claude prompt 的结构化文本。"""
        lines = ["<composition_analysis>"]

        lines.append(f"我方阵容: {', '.join(result.my_team)}")
        if result.enemy_team:
            lines.append(f"敌方阵容: {', '.join(result.enemy_team)}")

        lines.append("")
        lines.append(f"角色分布: 坦克 {result.my_roles['tank']}/1 | 输出 {result.my_roles['damage']}/2 | 支援 {result.my_roles['support']}/2")
        if not result.is_valid_1_2_2:
            lines.append("⚠️ 角色分布不符合标准 1-2-2（1坦克 2输出 2支援）！")
            lines.append("  综合评分已应用合规惩罚（×0.65），请优先修复角色分布。")
            if result.balance_issues:
                for issue in result.balance_issues:
                    lines.append(f"  • {issue}")

        lines.append("")
        lines.append(f"体系协同评分: {result.synergy_score:.0f}/100")
        lines.append(f"角色均衡评分: {result.balance_score:.0f}/100")

        if result.enemy_team:
            lines.append(f"克制覆盖评分: {result.counter_score:.0f}/100")
            lines.append(f"综合评分: {result.overall_score:.0f}/100")

        if result.system_analysis:
            lines.append("")
            lines.append(result.system_analysis)

        if result.uncountered_enemies:
            lines.append(f"未形成克制的敌方英雄: {', '.join(result.uncountered_enemies)}")

        if result.unaddressed_threats:
            lines.append(f"我方被敌方克制的英雄: {', '.join(result.unaddressed_threats)}")

        if result.swap_recommendations:
            lines.append("")
            lines.append("换人候选（算法预计算，供参考）:")
            for i, rec in enumerate(result.swap_recommendations, 1):
                lines.append(
                    f"  {i}. 换 {self._name(rec['swap_out'])} → "
                    f"{self._name(rec['swap_in'])} "
                    f"(评分: {rec['score']}/100, 理由: {rec['reason']})"
                )

        lines.append("</composition_analysis>")
        return "\n".join(lines)

    # ── 内部方法 ─────────────────────────────────────

    def _load_data(self) -> None:
        """加载并合并英雄数据。"""
        # 1. heroes.json（目录 — role, system, difficulty）
        if _HEROES_DIR.exists():
            heroes_data = json.loads(_HEROES_DIR.read_text(encoding="utf-8"))
            for role in ROLE_ORDER:
                for h in heroes_data.get("heroes", {}).get(role, []):
                    hid = h["id"]
                    if hid not in self._heroes:
                        self._heroes[hid] = HeroInfo(
                            id=hid,
                            name_cn=h.get("name_cn", hid),
                            name_en=h.get("name_en", hid),
                            role=role,
                            systems=h.get("system", []),
                            difficulty=h.get("difficulty", 2),
                            counters=[],
                            countered_by=[],
                        )
                    else:
                        self._heroes[hid].role = role
                        self._heroes[hid].systems = h.get("system", [])

        # 2. counters data（克制关系）
        if _COUNTERS_DATA.exists():
            counters = json.loads(_COUNTERS_DATA.read_text(encoding="utf-8"))
            for hid, data in counters.get("counters", {}).items():
                if hid in ("description", "systems"):
                    continue
                if hid in self._heroes:
                    self._heroes[hid].counters = data.get("counters", [])
                    cby = data.get("countered_by", {})
                    all_cby = (
                        cby.get("tank", []) +
                        cby.get("damage", []) +
                        cby.get("support", [])
                    )
                    self._heroes[hid].countered_by = all_cby

        # 3. synonyms
        if _SYNONYMS_DATA.exists():
            syns = json.loads(_SYNONYMS_DATA.read_text(encoding="utf-8"))
            self._synonyms = {k: v for k, v in syns.items() if not k.startswith("_")}

    def _resolve(self, name: str) -> Optional[str]:
        """解析英雄名称为标准 ID。"""
        key = name.lower().strip()
        if key in self._heroes:
            return key
        if key in self._synonyms:
            return self._synonyms[key]
        # 模糊匹配
        for syn_key, syn_val in self._synonyms.items():
            if syn_key in key:
                return syn_val
        return None

    def _name(self, hero_id: str) -> str:
        h = self._heroes.get(hero_id)
        return h.name_cn if h else hero_id

    def _count_systems(self, hero_ids: list[str]) -> dict[str, int]:
        """统计体系分布。"""
        counts: dict[str, int] = {}
        for hid in hero_ids:
            hero = self._heroes.get(hid)
            if hero:
                for sys in hero.systems:
                    counts[sys] = counts.get(sys, 0) + 1
        return counts

    def _score_synergy(self, hero_ids: list[str]) -> float:
        """评分体系协同（0-100）。

        规则:
          - ≥4 人共享同一体系 → 90-100
          - ≥3 人共享同一体系 → 70-89
          - 2 人共享 → 40-69
          - 无共享 → 0-39
        """
        systems = self._count_systems(hero_ids)
        if not systems:
            return 30.0

        max_count = max(systems.values())
        total = len(hero_ids)
        ratio = max_count / total

        if ratio >= 0.8:        # 4+/5 → 85-100
            return min(100.0, 85.0 + ratio * 15)
        elif ratio >= 0.6:      # 3/5 → 65-84
            return min(100.0, 65.0 + ratio * 15)
        elif ratio >= 0.4:      # 2/5 → 40-64
            return min(100.0, 40.0 + ratio * 20)
        else:
            return max(0.0, ratio * 100)

    def _count_roles(self, hero_ids: list[str]) -> dict[str, int]:
        """统计角色分布。"""
        counts = {"tank": 0, "damage": 0, "support": 0}
        for hid in hero_ids:
            hero = self._heroes.get(hid)
            if hero and hero.role in counts:
                counts[hero.role] += 1
        return counts

    def _score_balance(self, hero_ids: list[str]) -> tuple[float, bool, list[str]]:
        """评分角色均衡（0-100），严格按 1-2-2 标准。

        OW 5v5 标准阵容: 1 坦克 + 2 输出 + 2 支援。
        任何偏离都视为不合规。

        Returns:
            (score, is_valid, issues) — 分数 0-100, 是否合规, 问题列表。
        """
        role_counts = self._count_roles(hero_ids)
        t, d, s = role_counts["tank"], role_counts["damage"], role_counts["support"]
        issues: list[str] = []
        score = 100.0
        is_valid = True

        # 坦克: 必须是 1
        if t == 0:
            score -= 50
            is_valid = False
            issues.append(f"缺少坦克（当前 {t}，需要 1）")
        elif t > 1:
            score -= 25 * (t - 1)
            is_valid = False
            issues.append(f"坦克过多（当前 {t}，需要 1）")

        # 输出: 必须是 2
        if d < 2:
            score -= 25 * (2 - d)
            is_valid = False
            issues.append(f"输出不足（当前 {d}，需要 2）")
        elif d > 2:
            score -= 20 * (d - 2)
            is_valid = False
            issues.append(f"输出过多（当前 {d}，需要 2）")

        # 支援: 必须是 2
        if s < 2:
            score -= 35 * (2 - s)
            is_valid = False
            issues.append(f"支援不足（当前 {s}，需要 2）")
        elif s > 2:
            score -= 20 * (s - 2)
            is_valid = False
            issues.append(f"支援过多（当前 {s}，需要 2）")

        return max(0.0, score), is_valid, issues

    def _score_counter_coverage(self, my_ids: list[str], enemy_ids: list[str]) -> float:
        """评分克制覆盖（0-100）。

        每个敌方英雄，我方至少有一人克制他 → 计 1 分。
        """
        if not enemy_ids:
            return 0.0

        covered = 0
        for eid in enemy_ids:
            for mid in my_ids:
                hero = self._heroes.get(mid)
                if hero and eid in hero.counters:
                    covered += 1
                    break

        return (covered / len(enemy_ids)) * 100

    def _find_uncountered(self, my_ids: list[str], enemy_ids: list[str]) -> list[str]:
        """找出我方无人克制的敌方英雄。"""
        uncountered = []
        for eid in enemy_ids:
            countered = False
            for mid in my_ids:
                hero = self._heroes.get(mid)
                if hero and eid in hero.counters:
                    countered = True
                    break
            if not countered:
                uncountered.append(eid)
        return uncountered

    def _find_threats(self, my_ids: list[str], enemy_ids: list[str]) -> list[str]:
        """找出被敌方克制的我方英雄（存在显著劣势对位）。"""
        threats = []
        for mid in my_ids:
            hero = self._heroes.get(mid)
            if hero:
                for eid in enemy_ids:
                    if mid in hero.countered_by:
                        if mid not in threats:
                            threats.append(mid)
        return threats

    def _analyze_systems(self, my_ids: list[str], enemy_ids: list[str]) -> str:
        """生成体系分析文本。"""
        my_sys = self._count_systems(my_ids)
        enemy_sys = self._count_systems(enemy_ids) if enemy_ids else {}

        dominant_my = max(my_sys, key=my_sys.get) if my_sys else None
        dominant_enemy = max(enemy_sys, key=enemy_sys.get) if enemy_sys else None

        parts = []

        if dominant_my:
            sys_name = SYSTEM_NAMES.get(dominant_my, dominant_my)
            count = my_sys[dominant_my]
            parts.append(f"我方主力体系: {sys_name}（{count}/{len(my_ids)} 人）")

        if dominant_enemy:
            sys_name = SYSTEM_NAMES.get(dominant_enemy, dominant_enemy)
            count = enemy_sys[dominant_enemy]
            parts.append(f"敌方主力体系: {sys_name}（{count}/{len(enemy_ids)} 人）")

        # 体系克制关系
        if dominant_my and dominant_enemy:
            if SYSTEM_COUNTERS.get(dominant_my) == dominant_enemy:
                parts.append("体系优势: 我方体系克制敌方体系")
            elif SYSTEM_COUNTERS.get(dominant_enemy) == dominant_my:
                parts.append("体系劣势: 敌方体系克制我方体系")
            elif dominant_my == dominant_enemy:
                parts.append("体系均势: 双方使用相同体系，拼执行")

        return "; ".join(parts) if parts else ""

    def _recommend_swaps(self, my_ids: list[str], enemy_ids: list[str],
                         balance_issues: list[str] | None = None,
                         my_roles: dict[str, int] | None = None) -> list[dict]:
        """推荐换人。

        策略（按优先级）:
          1. 角色不合规 → 优先修角色分布（1-2-2 是前提）
          2. 找出我方被敌方克制的英雄 → 同角色替换
          3. 无人克制的敌方 → 补克制位
        """
        recommendations: list[dict] = []
        my_systems = self._count_systems(my_ids)
        dominant_system = max(my_systems, key=my_systems.get) if my_systems else None

        roles = my_roles or self._count_roles(my_ids)
        t, d, s = roles["tank"], roles["damage"], roles["support"]

        # ── 优先级 1: 修复不合规的角色分布 ──
        if balance_issues:
            # 坦克过多 → 换掉一个坦克
            if t > 1:
                # 找最应该被换掉的坦克：被敌方克制最多的
                tanks_in_team = [hid for hid in my_ids
                                 if self._heroes.get(hid) and self._heroes[hid].role == "tank"]
                worst_tank = tanks_in_team[0]
                worst_threats = 0
                for tid in tanks_in_team:
                    hero = self._heroes.get(tid)
                    threat_count = sum(1 for eid in enemy_ids if hero and tid in hero.countered_by)
                    if threat_count >= worst_threats:
                        worst_threats = threat_count
                        worst_tank = tid

                # 推荐改成什么？看缺少什么角色
                needed_role = None
                if d < 2:
                    needed_role = "damage"
                elif s < 2:
                    needed_role = "support"

                if needed_role:
                    candidates = []
                    for hid, hero in self._heroes.items():
                        if hid in my_ids:
                            continue
                        if hero.role != needed_role:
                            continue
                        score = 0.0
                        for eid in enemy_ids:
                            if eid in hero.counters:
                                score += 25
                        if dominant_system and dominant_system in hero.systems:
                            score += 20
                        if score > 0:
                            candidates.append((hid, score))
                    candidates.sort(key=lambda x: x[1], reverse=True)
                    if candidates:
                        best_id, best_score = candidates[0]
                        role_label = ROLE_NAMES.get(needed_role, needed_role)
                        recommendations.append({
                            "swap_out": worst_tank,
                            "swap_in": best_id,
                            "score": round(best_score),
                            "reason": f"阵容需要{role_label}（当前 {t}-{d}-{s}，标准 1-2-2），替换多余坦克",
                        })

            # 支援不足 → 建议补辅助
            if s < 2 and not any(r["swap_in"] for r in recommendations if
                                self._heroes.get(r.get("swap_in", "")) and
                                self._heroes[r["swap_in"]].role == "support"):
                # 找最弱的输出或多余坦克换辅助
                weak_link = None
                if d > 2:
                    for hid in my_ids:
                        if self._heroes.get(hid) and self._heroes[hid].role == "damage":
                            weak_link = hid
                            break
                if not weak_link and t > 1:
                    for hid in my_ids:
                        if self._heroes.get(hid) and self._heroes[hid].role == "tank" and hid not in [r.get("swap_out") for r in recommendations]:
                            weak_link = hid
                            break

                if weak_link:
                    candidates = []
                    for hid, hero in self._heroes.items():
                        if hid in my_ids:
                            continue
                        if hero.role != "support":
                            continue
                        score = 0.0
                        if dominant_system and dominant_system in hero.systems:
                            score += 25
                        for eid in enemy_ids:
                            if eid in hero.counters:
                                score += 15
                        # 能保住被克制的队友加分
                        threats = self._find_threats(my_ids, enemy_ids)
                        for tid in threats:
                            t_hero = self._heroes.get(tid)
                            if t_hero and tid in hero.counters:  # actually countered_by protection
                                pass  # healers don't directly counter
                        if score > 10:
                            candidates.append((hid, score))
                    candidates.sort(key=lambda x: x[1], reverse=True)
                    if candidates:
                        best_id, best_score = candidates[0]
                        recommendations.append({
                            "swap_out": weak_link,
                            "swap_in": best_id,
                            "score": round(best_score),
                            "reason": f"需要双支援（当前 {t}-{d}-{s}，标准 1-2-2），补充治疗",
                        })

        # ── 优先级 2: 克制优化（仅在不破坏角色分布前提下）──
        threats = self._find_threats(my_ids, enemy_ids)

        for swap_out_id in threats:
            # 跳过已在推荐中要换掉的
            if swap_out_id in [r["swap_out"] for r in recommendations]:
                continue

            swap_out = self._heroes.get(swap_out_id)
            if not swap_out:
                continue

            candidates = []
            for hid, hero in self._heroes.items():
                if hid in my_ids or hid in [r["swap_in"] for r in recommendations]:
                    continue
                if hero.role != swap_out.role:
                    continue

                score = 0.0
                for eid in enemy_ids:
                    if eid in hero.counters:
                        score += 25
                if dominant_system and dominant_system in hero.systems:
                    score += 20
                score += (4 - hero.difficulty) * 5

                if score > 0:
                    candidates.append((hid, score))

            candidates.sort(key=lambda x: x[1], reverse=True)
            if candidates:
                best_id, best_score = candidates[0]
                recommendations.append({
                    "swap_out": swap_out_id,
                    "swap_in": best_id,
                    "score": round(best_score),
                    "reason": self._generate_swap_reason(swap_out_id, best_id, enemy_ids),
                })

        # ── 优先级 3: 应对无人克制的敌方 ──
        uncountered = self._find_uncountered(my_ids, enemy_ids)
        if len(recommendations) < 3 and uncountered:
            for eid in uncountered[:2]:
                if len(recommendations) >= 3:
                    break
                candidates = []
                for hid, hero in self._heroes.items():
                    if hid in my_ids or hid in [r["swap_in"] for r in recommendations]:
                        continue
                    if eid in hero.counters:
                        score = 25.0
                        if dominant_system and dominant_system in hero.systems:
                            score += 15
                        candidates.append((hid, score))

                if candidates:
                    candidates.sort(key=lambda x: x[1], reverse=True)
                    best_id, best_score = candidates[0]
                    best_role = self._heroes.get(best_id)
                    best_role_name = best_role.role if best_role else ""
                    for mid in my_ids:
                        if mid in [r["swap_out"] for r in recommendations]:
                            continue
                        mid_hero = self._heroes.get(mid)
                        if mid_hero and mid_hero.role == best_role_name:
                            recommendations.append({
                                "swap_out": mid,
                                "swap_in": best_id,
                                "score": round(best_score),
                                "reason": f"增强对{self._name(eid)}的压制",
                            })
                            break

        return recommendations[:3]  # 最多 3 条推荐

    def _generate_swap_reason(self, swap_out: str, swap_in: str, enemy_ids: list[str]) -> str:
        """生成换人理由简述。"""
        in_hero = self._heroes.get(swap_in)
        if not in_hero:
            return "数据不足"

        out_name = self._name(swap_out)
        in_name = self._name(swap_in)

        countered_enemies = [e for e in enemy_ids if e in in_hero.counters]
        if countered_enemies:
            names = ", ".join(self._name(e) for e in countered_enemies[:3])
            return f"{in_name}克制{names}，替换被压制的{out_name}"

        return f"{in_name}体系更契合当前阵容"

    def _overall(self, result: CompositionResult) -> float:
        """计算综合评分（加权平均 + 合规惩罚，上限 100）。

        不合规阵容（非 1-2-2）乘以 0.65 惩罚系数，
        因为角色分布是阵容有效性的前提。
        """
        if result.enemy_team:
            score = (
                result.synergy_score * 0.30
                + result.balance_score * 0.20
                + result.counter_score * 0.50
            )
        else:
            score = (
                result.synergy_score * 0.55
                + result.balance_score * 0.45
            )

        # 不合规阵容惩罚
        if not result.is_valid_1_2_2:
            score *= 0.65

        return min(100.0, score)
