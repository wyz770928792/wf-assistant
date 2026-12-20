# -*- coding: utf-8 -*-
"""紫卡词条分析：按武器类型判断词条好坏、给洗卡建议"""

# 各武器类型的热门（有价值的）正向词条
GOOD = {
    "rifle": {
        "base_damage_/_melee_damage": 3, "multishot": 3, "critical_chance": 3,
        "critical_damage": 3, "fire_rate_/_attack_speed": 2, "status_chance": 2,
        "toxin_damage": 2, "cold_damage": 2, "heat_damage": 2, "electric_damage": 2,
        "status_damage": 2, "reload_speed": 1, "magazine_capacity": 1,
        "damage_vs_grineer": 2,
    },
    "shotgun": {
        "base_damage_/_melee_damage": 3, "multishot": 3, "critical_chance": 3,
        "critical_damage": 3, "status_chance": 2, "fire_rate_/_attack_speed": 2,
        "toxin_damage": 2, "cold_damage": 2, "heat_damage": 2, "electric_damage": 2,
        "reload_speed": 1, "punch_through": 1,
    },
    "pistol": {
        "base_damage_/_melee_damage": 3, "multishot": 3, "critical_chance": 3,
        "critical_damage": 3, "fire_rate_/_attack_speed": 2, "status_chance": 2,
        "toxin_damage": 2, "cold_damage": 2, "heat_damage": 2, "electric_damage": 2,
        "reload_speed": 1, "punch_through": 1,
    },
    "melee": {
        "base_damage_/_melee_damage": 3, "fire_rate_/_attack_speed": 3,
        "critical_chance": 3, "critical_damage": 3, "status_chance": 2,
        "range": 2, "combo_duration": 2, "melee_damage_on_heavy_attack": 2,
        "toxin_damage": 2, "cold_damage": 2, "heat_damage": 2, "electric_damage": 2,
        "channeling_efficiency": 1,
    },
    "archgun": {
        "base_damage_/_melee_damage": 3, "multishot": 3, "critical_chance": 3,
        "critical_damage": 3, "fire_rate_/_attack_speed": 2, "status_chance": 2,
    },
}

# 废词条（出负面时影响不大）
DUMP = {
    "zoom", "recoil", "ammo_maximum", "projectile_speed", "parry_angle",
    "channeling_damage", "slam_attack_damage", "finisher_damage",
    "chance_to_gain_extra_combo_count", "chance_to_gain_combo_count",
    "ammo_efficiency", "magazine_reloaded_s_when_holstered",
    "weak_point_critical_chance", "weak_point_damage",
    "damage_to_orokin", "damage_to_scaldra", "damage_to_techrot",
}

# 各类型「理想负面词条」：出这些负面不影响武器发挥
NEG_GOOD = {
    "rifle": ["zoom", "recoil", "ammo_maximum", "projectile_speed", "punch_through",
              "damage_to_orokin", "weak_point_damage", "weak_point_critical_chance"],
    "shotgun": ["zoom", "recoil", "ammo_maximum", "projectile_speed", "punch_through",
                "damage_to_orokin", "weak_point_damage"],
    "pistol": ["zoom", "recoil", "ammo_maximum", "projectile_speed", "punch_through",
               "damage_to_orokin", "weak_point_damage"],
    "melee": ["finisher_damage", "slam_attack_damage", "channeling_damage", "parry_angle",
              "chance_to_gain_combo_count", "chance_to_gain_extra_combo_count", "zoom"],
    "archgun": ["zoom", "recoil", "ammo_maximum", "projectile_speed", "damage_to_orokin"],
}

RATING = [(14, "极品", "词条组合极佳，建议卖掉或自用"),
          (9, "优秀", "已经很能打，可保留"),
          (5, "一般", "勉强能用，可考虑洗"),
          (0, "不理想", "词条偏废，建议继续洗")]


def analyze(riven_type, stats):
    """stats: [(slug, positive, value)] → dict"""
    table = GOOD.get(riven_type or "rifle", GOOD["rifle"])
    score = 0.0
    detail = []
    for slug, positive, value in stats:
        if positive:
            w = table.get(slug, 0)
            score += w
            if slug in DUMP:
                detail.append((slug, "废词条（正面对价值低）", 0))
            elif w >= 3:
                detail.append((slug, "热门核心词条", w))
            elif w >= 1:
                detail.append((slug, "有用", w))
            else:
                detail.append((slug, "价值低", 0))
        else:
            if slug in DUMP:
                score += 1.5
                detail.append((slug, "废词条负面（完美）", 1.5))
            elif table.get(slug, 0) >= 2:
                score -= 3
                detail.append((slug, "负面砍在核心词条（很伤）", -3))
            else:
                score -= 1
                detail.append((slug, "负面（一般）", -1))
    score = max(0.0, score)
    rating, advice = RATING[-1][1:]
    for th, r, a in RATING:
        if score >= th:
            rating, advice = r, a
            break
    popular = [k for k, v in table.items() if v >= 3]
    # 理想负面词条：按武器类型给，最多 8 个
    neg_pool = NEG_GOOD.get(riven_type or "rifle", NEG_GOOD["rifle"])
    popular_negative = [k for k in neg_pool if k not in table][:8]
    return {"score": round(score, 1), "rating": rating, "advice": advice,
            "detail": detail, "popular": popular,
            "popular_negative": popular_negative}


# ==================== 推荐词条（买卡首选） ====================
# 给不知道选什么词条的新手：按武器类型给一套「通用、好买、好卖」的词条组合
RECOMMEND = {
    "rifle": {
        "pos": ["critical_chance", "critical_damage", "multishot"],
        "neg": "zoom",
        "label": "暴击率 + 暴击伤害 + 多重射击",
        "neg_label": "变焦（废负面）",
    },
    "shotgun": {
        "pos": ["critical_chance", "critical_damage", "multishot"],
        "neg": "zoom",
        "label": "暴击率 + 暴击伤害 + 多重射击",
        "neg_label": "变焦（废负面）",
    },
    "pistol": {
        "pos": ["critical_chance", "critical_damage", "multishot"],
        "neg": "zoom",
        "label": "暴击率 + 暴击伤害 + 多重射击",
        "neg_label": "变焦（废负面）",
    },
    "melee": {
        "pos": ["critical_chance", "critical_damage", "base_damage_/_melee_damage"],
        "neg": "finisher_damage",
        "label": "暴击率 + 暴击伤害 + 伤害",
        "neg_label": "处决伤害（废负面）",
    },
    "archgun": {
        "pos": ["critical_chance", "critical_damage", "multishot"],
        "neg": "zoom",
        "label": "暴击率 + 暴击伤害 + 多重射击",
        "neg_label": "变焦（废负面）",
    },
}


def recommend(riven_type):
    """按武器类型返回推荐词条：{'pos': [slug...], 'neg': slug, 'label': zh, 'neg_label': zh}"""
    t = riven_type if riven_type in RECOMMEND else "rifle"
    x = RECOMMEND[t]
    return {"pos": list(x["pos"]), "neg": x["neg"], "label": x["label"],
            "neg_label": x["neg_label"], "type": t}
