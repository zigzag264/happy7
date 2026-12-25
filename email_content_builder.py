# -*- coding: utf-8 -*-
"""
邮件内容组装模块 — HTML 统一格式
供 email_daily_digest.py 和 email_push_notify.py 共用。

纯函数，无网络 IO：
  1. load_data()        — 读取 3 个 JSON 数据文件
  2. validate_data()    — 校验数据完整性，返回 (errors, warnings)
  3. build_html_digest() — 渲染 HTML 邮件正文（每日汇总）
"""

import os
import sys
import json
import base64
import struct
import zlib
from itertools import combinations

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from freshness import check_freshness

HISTORY_FILE     = os.path.join(BASE_DIR, "data", "lottery_history.json")
PREDICTIONS_FILE = os.path.join(BASE_DIR, "data", "ai_predictions.json")
HIT_HISTORY_FILE = os.path.join(BASE_DIR, "data", "predictions_history.json")


def _load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_data():
    """加载全部 3 个数据源，各自独立异常隔离。"""
    result = {"lottery_history": None, "ai_predictions": None, "hit_history": None}
    try:
        result["lottery_history"] = _load(HISTORY_FILE)
        print(f"  ✓ 大乐透历史加载成功 ({len(result['lottery_history'].get('data', []))} 期)")
    except Exception as e:
        print(f"  ✗ 大乐透历史加载失败: {e}")
    try:
        result["ai_predictions"] = _load(PREDICTIONS_FILE)
        print(f"  ✓ 大乐透AI预测加载成功 ({len(result['ai_predictions'].get('models', []))} 个模型)")
    except Exception as e:
        print(f"  ✗ 大乐透AI预测加载失败: {e}")
    try:
        result["hit_history"] = _load(HIT_HISTORY_FILE)
        recs = result["hit_history"].get("predictions_history", []) if result["hit_history"] else []
        print(f"  ✓ 大乐透命中历史加载成功 ({len(recs)} 期记录)")
    except Exception as e:
        print(f"  ✗ 大乐透命中历史加载失败: {e}")
    return result


def validate_data(data):
    """校验数据完整性。返回 (errors, warnings)

    errors 阻断推送（由调用方决定退出），warnings 仅提示。
    其中"预测目标期必须是下一期未开奖"为硬校验：
      已开奖 / 期号异常 / 与系统计算的下一期不一致 → errors，拒绝推送。
    """
    errors, warnings = [], []
    lh = data.get("lottery_history")
    if lh is None:
        errors.append("开奖历史文件加载失败")
    elif not lh.get("data"):
        errors.append("开奖历史数据为空")
    pred = data.get("ai_predictions")
    if pred is None:
        warnings.append("AI 预测文件加载失败，预测栏将显示为空")
    elif not pred.get("models"):
        warnings.append("暂无可用 AI 预测数据")
    hist = data.get("hit_history")
    if hist is None:
        warnings.append("命中历史文件加载失败，命中栏将显示为空")
    elif not hist.get("predictions_history"):
        warnings.append("暂无命中历史记录")

    # ---- 硬校验：推送的预测必须是"下一期未开奖"的数据 ----
    if lh is not None and pred is not None:
        latest_list = lh.get("data") or []
        latest_period = str((latest_list[0].get("period", "") if latest_list else "") or "")
        next_period = str(((lh.get("next_draw") or {}).get("next_period", "")) or "")
        target = str(pred.get("target_period", "") or "")

        if not target:
            errors.append("AI 预测缺少目标期号（target_period），无法确认其为下一期未开奖，拒绝推送")
        elif not (target.isdigit() and latest_period.isdigit() and next_period.isdigit()):
            errors.append(
                f"期号格式异常，拒绝推送（预测目标期={target or '空'}, 最新开奖期={latest_period or '空'}, 系统下一期={next_period or '空'}）"
            )
        elif int(target) <= int(latest_period):
            errors.append(
                f"预测目标为第 {target} 期，该期已开奖（最新开奖第 {latest_period} 期），"
                f"推送的预测已过期，拒绝推送"
            )
        elif int(target) != int(next_period):
            # 未开奖但期号与系统计算的下一期不一致（数据不同步/竞态）
            errors.append(
                f"预测目标为第 {target} 期，与系统计算的下一期未开奖（第 {next_period} 期）不一致，拒绝推送"
            )
        # else: target == next_period，正是下一期未开奖 ✅

    # ---- 硬校验：数据必须相对北京时间是新鲜的 ----
    # 定时任务可能延迟数小时；数据未跟上开奖节奏时，即使文件内部自洽也不能推送。
    fresh_errors, fresh_warnings = check_freshness(lh)
    errors.extend(fresh_errors)
    warnings.extend(fresh_warnings)
    return errors, warnings


# ==================== 共用 HTML 构建 ====================

_SECTION = '<h2 style="font-size:14px;color:#0f172a;font-weight:700;border-left:3px solid #3b82f6;padding-left:10px;margin:18px 0 10px;letter-spacing:0.2px">{}</h2>'


def _ball(num, color, size=24, font_size=11):
    # 前区用红色，后区用蓝色（视觉区分）
    bg = "#ef4444" if color == "front" else "#3b82f6"
    return f'<span style="display:inline-block;width:{size}px;height:{size}px;line-height:{size}px;text-align:center;border-radius:50%;background:{bg};color:#fff;font-size:{font_size}px;font-weight:700;margin:0 1.5px">{num}</span>'


def _build_latest_draw_html(latest, nd):
    """最新开奖 + 下期预告 HTML（大乐透 5+2）"""
    if not latest:
        return '<p style="color:#94a3b8;font-size:11px">(暂无数据)</p>'
    fronts = "".join(_ball(b, "front") for b in latest.get("front_balls", []))
    backs = "".join(_ball(b, "back") for b in latest.get("back_balls", []))
    html = f'''
    <table style="width:100%;border-collapse:collapse;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden">
      <tr><td style="padding:10px 14px">
        <div style="font-size:13px;font-weight:700;color:#0f172a;margin-bottom:6px">
          第{latest.get("period","")}期 · {latest.get("date","")}
        </div>
        <div style="margin-bottom:4px">{fronts}</div>
        <div style="margin-top:2px">{backs}</div>
      </td></tr>
    </table>'''
    if nd:
        html += f'''
    <table style="width:100%;border-collapse:collapse;background:#f0f9ff;border:1px solid #e0f2fe;border-radius:10px;overflow:hidden;margin-top:6px">
      <tr><td style="padding:8px 14px">
        <span style="font-size:11px;color:#64748b">下期预告</span>
        <span style="font-size:13px;font-weight:700;color:#0f172a;margin-left:6px">{nd.get("next_period","")}</span>
        <span style="font-size:11px;color:#475569;margin-left:6px">{nd.get("next_date_display","")} {nd.get("weekday","")} {nd.get("draw_time","21:25")}</span>
      </td></tr>
    </table>'''
    return html


# ==================== 奖金统计（大乐透中奖规则） ====================

# 每组预测按 1 注 5+2 计，单注 2 元
BET_COST = 2

# (前区命中数, 后区命中数) -> 单注奖金（元）
# 一等奖(5+2)、二等奖(5+1) 为浮动奖金，按参考值估算；三~九等奖为固定奖金
PRIZE_TABLE = {
    (5, 2): 5_000_000,  # 一等奖（浮动参考值）
    (5, 1): 100_000,    # 二等奖（浮动参考值）
    (5, 0): 10_000,     # 三等奖
    (4, 2): 3_000,      # 四等奖
    (4, 1): 300,        # 五等奖
    (3, 2): 200,        # 六等奖
    (4, 0): 100,        # 七等奖
    (3, 1): 15,         # 八等奖
    (2, 2): 15,         # 八等奖
    (3, 0): 5,          # 九等奖
    (2, 1): 5,          # 九等奖
    (1, 2): 5,          # 九等奖
    (0, 2): 5,          # 九等奖
}


def calculate_prize(front_hit, back_hit):
    """按大乐透中奖规则计算单注奖金（元），未中奖返回 0。"""
    return PRIZE_TABLE.get((front_hit, back_hit), 0)


def _build_prize_ranking_html(hist, pred=None, limit=5):
    """最奖排序 — 按「模型+策略」汇总历史累计预测奖金总数及 5/4/≥3 球次数、期数、最高，取 Top N（每模型仅保留一条）。"""
    records = (hist or {}).get("predictions_history", []) or []
    if not records:
        return '<p style="color:#94a3b8;font-size:11px;padding:10px">(暂无命中记录)</p>'

    stats = {}
    for rec in records:
        for m in rec.get("models", []):
            mid = m.get("model_id") or m.get("model_name", "—")
            mname = m.get("model_name", "—")
            for group in m.get("predictions", []):
                hr = group.get("hit_result")
                if not hr:
                    continue
                strategy = group.get("strategy") or "—"
                key = (mid, strategy)
                s = stats.setdefault(key, {
                    "model": mname, "strategy": strategy,
                    "prize": 0, "hit5": 0, "hit4": 0, "ge3": 0,
                    "games": 0, "max_hits": 0,
                })
                front = hr.get("front_hit_count", 0)
                back = hr.get("back_hit_count", 0)
                total = hr.get("total_hits", front + back)
                s["prize"] += calculate_prize(front, back)
                s["games"] += 1
                s["max_hits"] = max(s["max_hits"], total)
                if total == 5:
                    s["hit5"] += 1
                elif total == 4:
                    s["hit4"] += 1
                if total >= 3:
                    s["ge3"] += 1

    current = {}
    for m in (pred or {}).get("models", []):
        mid = m.get("model_id") or m.get("model_name", "—")
        for group in m.get("predictions", []):
            current[(mid, group.get("strategy") or "—")] = group

    arr = []
    seen_models = set()
    for key, r in sorted(
        stats.items(),
        key=lambda kv: (
            -kv[1]["prize"], -kv[1]["hit5"], -kv[1]["hit4"],
            -kv[1]["ge3"], kv[1]["model"], kv[1]["strategy"],
        ),
    ):
        # 每个模型只保留奖金最高的一条「模型+策略」
        if key[0] in seen_models:
            continue
        seen_models.add(key[0])
        arr.append((key, r))
        if len(arr) >= limit:
            break

    cell = "padding:4px 5px;font-size:10px;line-height:1.4;"
    head = "padding:4px 5px;color:#64748b;font-size:9px;font-weight:600;background:#f8fafc;white-space:nowrap;"
    rows = ""
    for i, ((mid, strategy), r) in enumerate(arr):
        bg = _row_bg(i)
        g = current.get((mid, strategy))
        if g:
            fronts = "".join(_ball(b, "front", size=16, font_size=8) for b in g.get("front_balls", []))
            backs = "".join(_ball(b, "back", size=16, font_size=8) for b in g.get("back_balls", []))
            gid = f'<span style="color:#94a3b8;font-size:9px">G{g.get("group_id", "")}</span> ' if g.get("group_id") is not None else ""
            numbers = f'{gid}{fronts}<span style="color:#94a3b8;margin:0 1px">|</span>{backs}'
        else:
            numbers = '<span style="color:#94a3b8">—</span>'
        rows += f'''
        <tr style="background:{bg}">
          <td style="{cell}text-align:center;font-weight:700">{_medal(i)}</td>
          <td style="{cell}"><div style="font-weight:600;color:#0f172a;white-space:nowrap">{r["model"]}</div><div style="font-size:9px;color:#64748b;white-space:nowrap">{r["strategy"]}</div></td>
          <td style="{cell}text-align:center;color:#059669;font-weight:700;white-space:nowrap">¥{r["prize"]:,}</td>
          <td style="{cell}text-align:center;color:#475569;white-space:nowrap">{r["games"]}期</td>
          <td style="{cell}text-align:center;color:#475569;white-space:nowrap">{r["max_hits"]}球</td>
          <td style="{cell}text-align:center;color:#475569;white-space:nowrap">{r["hit5"]}/{r["hit4"]}/{r["ge3"]}</td>
          <td style="{cell}white-space:nowrap">{numbers}</td>
        </tr>'''

    return f'''
    <div style="font-size:10px;color:#94a3b8;margin-bottom:6px;line-height:1.5">
      按「模型+策略」累计奖金降序，每模型仅保留最高策略，取 Top {limit} · 一/二等奖按 500万/10万 估算 · 5/4/3 = 命中5球/4球/≥3球次数
    </div>
    <table style="width:100%;border-collapse:collapse;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden">
      <thead><tr style="background:#f8fafc">
        <th style="{head}text-align:center">#</th>
        <th style="{head}text-align:left">模型+策略</th>
        <th style="{head}text-align:center">总奖金</th>
        <th style="{head}text-align:center">期数</th>
        <th style="{head}text-align:center">最高次数</th>
        <th style="{head}text-align:center">5/4/3</th>
        <th style="{head}text-align:left">最新预测号码（前区|后区）</th>
      </tr></thead>
      <tbody>{rows}</tbody>
    </table>'''


def _build_predictions_html(pred, latest_period="", next_period="", hist=None):
    """AI 全部预测 HTML（含过期检测；模型按累计奖金总数降序，策略按奖金降序）"""
    if not pred or not pred.get("models"):
        return '<p style="color:#94a3b8;font-size:11px">(暂无预测数据)</p>'

    target = pred.get("target_period", "")
    # 检测预测是否已过期（目标期号 ≤ 最新开奖期号；isdigit 防越权路径 int() 崩溃）
    stale = (bool(target) and bool(latest_period)
             and str(target).isdigit() and str(latest_period).isdigit()
             and int(str(target)) <= int(str(latest_period)))
    if stale:
        warn = f'''
        <div style="background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:9px 12px;margin-bottom:10px;font-size:11px;color:#92400e;line-height:1.5">
          ⚠️ 当前 AI 预测目标为<b>第{target}期</b>，该期已开奖（最新开奖为第{latest_period}期），预测已过期。<br>
          下一期未开奖：<b>第{next_period}期</b>，待 AI 预测更新后将自动显示。
        </div>'''
    else:
        warn = ""

    # 模型累计命中统计，用于排序展示
    def _mid(m):
        return m.get("model_id") or m.get("model_name", "—")

    model_totals = {}
    strategy_totals = {}  # (model_id, strategy) -> 历史累计正确球数 + 奖金/花费
    for rec in (hist or {}).get("predictions_history", []) or []:
        for m in rec.get("models", []):
            s = model_totals.setdefault(_mid(m), {"total": 0, "back": 0, "prize": 0})
            for group in m.get("predictions", []):
                hr = group.get("hit_result")
                if not hr:
                    continue
                front = hr.get("front_hit_count", 0)
                back = hr.get("back_hit_count", 0)
                total = hr.get("total_hits", 0)
                prize = calculate_prize(front, back)
                s["total"] += total
                s["back"] += back
                s["prize"] += prize
                key = (_mid(m), group.get("strategy") or "—")
                st = strategy_totals.setdefault(key, {"front": 0, "back": 0, "prize": 0, "cost": 0})
                st["front"] += front
                st["back"] += back
                st["prize"] += prize
                st["cost"] += BET_COST

    original_order = {_mid(m): i for i, m in enumerate(pred["models"])}
    # 模型按累计奖金总数降序（同奖金再按累计命中、后区命中、原始顺序）
    models = sorted(
        pred["models"],
        key=lambda m: (
            -model_totals.get(_mid(m), {}).get("prize", 0),
            -model_totals.get(_mid(m), {}).get("total", 0),
            -model_totals.get(_mid(m), {}).get("back", 0),
            original_order.get(_mid(m), 0),
        ),
    )

    cell = "padding:3px 4px;font-size:10px;line-height:1.3;white-space:nowrap;"
    head = "padding:3px 4px;font-size:9px;color:#1e40af;font-weight:700;white-space:nowrap;"
    body = ""
    for mi, m in enumerate(models):
        preds = m.get("predictions", [])
        # 同一模型内策略按累计奖金降序（同奖金保持原顺序）
        preds = sorted(
            preds,
            key=lambda g: -strategy_totals.get((_mid(m), g.get("strategy") or "—"), {}).get("prize", 0),
        )
        span = max(len(preds), 1)
        model_bg = "#eff6ff" if mi % 2 == 0 else "#f8fafc"
        sep = ";border-top:1px solid #e2e8f0" if mi > 0 else ""
        if not preds:
            body += f'''
            <tr style="background:#ffffff">
              <td style="{cell}font-weight:700;color:#1e40af;white-space:nowrap;vertical-align:top;background:{model_bg}{sep}">{m["model_name"]}</td>
              <td style="{cell}text-align:center;color:#94a3b8{sep}">—</td>
              <td style="{cell}color:#94a3b8{sep}">暂无预测</td>
              <td style="{cell}color:#94a3b8{sep}">—</td>
              <td style="{cell}text-align:center;color:#94a3b8{sep}">—</td>
              <td style="{cell}text-align:center;color:#94a3b8{sep}">—</td>
            </tr>'''
            continue
        for i, g in enumerate(preds, 1):
            fronts = "".join(_ball(b, "front", size=16, font_size=8) for b in g.get("front_balls", []))
            backs = "".join(_ball(b, "back", size=16, font_size=8) for b in g.get("back_balls", []))
            bg = "#ffffff" if i % 2 == 1 else "#f8fafc"
            first = (i == 1)
            row_sep = sep if first else ""
            st = strategy_totals.get((_mid(m), g.get("strategy") or "—"), {})
            front_ok = st.get("front", 0)
            back_ok = st.get("back", 0)
            prize = st.get("prize", 0)
            cost = st.get("cost", 0)
            prize_color = "#059669" if prize > cost else "#b45309" if prize > 0 else "#94a3b8"
            model_cell = ""
            if first:
                model_cell = (f'<td rowspan="{span}" style="{cell}font-weight:700;color:#1e40af;'
                              f'white-space:nowrap;vertical-align:top;background:{model_bg}{sep}">{m["model_name"]}</td>')
            body += f'''
            <tr style="background:{bg}">
              {model_cell}
              <td style="{cell}width:34px;text-align:center;color:#3b82f6;font-weight:700;font-size:10px{row_sep}">G{g.get("group_id", i)}</td>
              <td style="{cell}font-weight:600;color:#0f172a;white-space:nowrap{row_sep}">{g.get("strategy", "—")}</td>
              <td style="{cell}white-space:nowrap{row_sep}">{fronts}<span style="color:#94a3b8;margin:0 1px">|</span>{backs}</td>
              <td style="{cell}text-align:center;white-space:nowrap{row_sep}"><span style="color:#ef4444;font-weight:600">{front_ok}球</span><span style="color:#94a3b8"> / </span><span style="color:#3b82f6;font-weight:600">{back_ok}球</span></td>
              <td style="{cell}text-align:center;white-space:nowrap{row_sep}"><span style="color:{prize_color};font-weight:700">¥{prize:,}</span><span style="color:#94a3b8"> / ¥{cost:,}</span></td>
            </tr>'''
    return f'''
    {warn}
    <div style="font-size:10px;color:#64748b;margin-bottom:8px;line-height:1.5">
      目标期号: {pred.get("target_period","")} · 模型数: {len(pred["models"])} · 按累计奖金降序 · 奖金/花费每组每期 2 元（一/二等奖按 500万/10万 估算）
    </div>
    <table style="width:100%;border-collapse:collapse;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden">
      <thead><tr style="background:#eff6ff">
        <th style="{head}text-align:left">模型</th>
        <th style="{head}text-align:center;width:34px">组</th>
        <th style="{head}text-align:left">策略</th>
        <th style="{head}text-align:left">号码（前区|后区）</th>
        <th style="{head}text-align:center">前区/后区</th>
        <th style="{head}text-align:center">总奖金/花费</th>
      </tr></thead>
      <tbody>{body}</tbody>
    </table>'''


def _medal(index):
    return {0: "🥇", 1: "🥈", 2: "🥉"}.get(index, f"{index + 1}")


def _row_bg(index):
    return "#fffbeb" if index == 0 else "#f8fafc" if index % 2 == 0 else "#ffffff"


# 组合板块中使用的模型简称（完整名称见「策略索引」）
MODEL_SHORT_NAMES = {
    "markov-chain": "马尔可夫",
    "bayesian-inference": "贝叶斯",
    "arima-time-series": "ARIMA",
    "monte-carlo": "蒙特卡洛",
    "ensemble-ml": "随机森林",
    "lstm-neural-network": "LSTM",
    "apriori-rules": "Apriori",
    "genetic-algorithm": "遗传",
    "hidden-markov-model": "HMM",
    "constraint-satisfaction": "CSP",
}


def _short_model_name(model_id, model_name):
    return MODEL_SHORT_NAMES.get(model_id, model_name)


def _build_group_map(pred):
    """model_id -> {strategy: G编号}，以当前预测的 group_id 为准。

    历史记录里的 group_id 会随入选策略变化而重排（同一策略在不同期可能是
    G1 或 G2），因此显示时统一以当前预测为稳定基准，避免图例与号码错位。
    """
    mapping = {}
    for m in (pred or {}).get("models", []):
        mid = m.get("model_id", "")
        groups = {}
        for g in m.get("predictions", []):
            gid = g.get("group_id")
            if gid is not None:
                groups[g.get("strategy", "—")] = f"G{gid}"
        if groups:
            mapping[mid] = groups
    return mapping


def _collect_ranking_stats(records):
    """按 模型+策略 汇总命中，附带本期与单期最多前区数据"""
    latest_record = records[0]
    stats = {}
    for rec in records:
        is_latest = rec is latest_record
        for m in rec.get("models", []):
            model_name = m.get("model_name", "—")
            for pred in m.get("predictions", []):
                hr = pred.get("hit_result")
                if not hr:
                    continue
                key = f"{model_name}|{pred.get('strategy', '—')}"
                s = stats.get(key)
                if s is None:
                    s = stats[key] = {
                        "model_id": m.get("model_id", ""),
                        "model": model_name,
                        "strategy": pred.get("strategy", "—"),
                        "total": 0, "best": 0, "games": 0,
                        "current": 0, "currentFront": 0, "backHit": 0,
                        "frontHits": "", "backHits": "", "totalFront": 0, "totalBack": 0,
                        "maxFront": 0, "balls": 0, "prize": 0,
                    }
                total = hr.get("total_hits", 0)
                front = hr.get("front_hit_count", 0)
                back = hr.get("back_hit_count", 0)
                s["total"] += total
                s["balls"] += len(pred.get("front_balls", [])) + len(pred.get("back_balls", []))
                s["games"] += 1
                s["totalFront"] += front
                s["totalBack"] += back
                s["prize"] += calculate_prize(front, back)
                s["maxFront"] = max(s["maxFront"], front)
                if total > s["best"]:
                    s["best"] = total
                if is_latest:
                    s["current"] = total
                    s["currentFront"] = front
                    s["backHit"] = back
                    front_hits = hr.get("front_hits", [])
                    s["frontHits"] = " ".join(front_hits) if front_hits else "—"
                    back_hits = hr.get("back_hits", [])
                    s["backHits"] = " ".join(back_hits) if back_hits else "—"
    return stats


def _pick_top_combos(rows, limit, pair_max=2, model_max=4):
    """从已按优先级排序的组合中挑选 Top N，施加双重上限：

    - 每个「模型+策略」最多出现 pair_max 次（默认 2）
    - 每个模型（不分策略）最多出现 model_max 次（默认 4）

    rows 每项含 keys：((model_id, strategy), (model_id, strategy))，
    单条组合会同时占用其两个成员的配额。
    """
    top, pair_appear, model_appear = [], {}, {}
    for r in rows:
        if len(top) >= limit:
            break
        pair_inc, model_inc = {}, {}
        for mid, strat in r["keys"]:
            pair_inc[(mid, strat)] = pair_inc.get((mid, strat), 0) + 1
            model_inc[mid] = model_inc.get(mid, 0) + 1
        if any(pair_appear.get(k, 0) + inc > pair_max for k, inc in pair_inc.items()):
            continue
        if any(model_appear.get(m, 0) + inc > model_max for m, inc in model_inc.items()):
            continue
        for k, inc in pair_inc.items():
            pair_appear[k] = pair_appear.get(k, 0) + inc
        for m, inc in model_inc.items():
            model_appear[m] = model_appear.get(m, 0) + inc
        top.append(r)
    return top


def _build_best_combo_html(hist, pred=None, limit=10, front_threshold=4):
    """最佳组合 — 两两合并两个「模型+策略」的号码并去重,
    单期前区命中 >= front_threshold 球计 1 次,按次数取 Top N。
    每个模型+策略下方用小字显示其最新未开奖预测。
    """
    records = hist.get("predictions_history", []) if hist else []
    if not records:
        return '<p style="color:#94a3b8;font-size:11px;padding:10px">(暂无命中记录)</p>'

    current = {}
    if pred:
        for model in pred.get("models", []):
            for group in model.get("predictions", []):
                current[(model.get("model_id"), group.get("strategy"))] = group
    group_map = _build_group_map(pred)

    stats = {}
    group_stats = {}  # (model_id, strategy) -> 该组自身历史前区命中 / 期数
    for rec in records:
        actual = rec.get("actual_result") or {}
        actual_front = set(actual.get("front_balls", []))

        entries = []
        for model in rec.get("models", []):
            model_id = model.get("model_id", "")
            model_name = model.get("model_name", "—")
            for group in model.get("predictions", []):
                if not group.get("hit_result"):
                    continue
                strategy = group.get("strategy", "—")
                gid = group_map.get(model_id, {}).get(strategy)
                short = _short_model_name(model_id, model_name)
                label = f"{short}·{gid}" if gid else f"{short}·{strategy}"
                gs = group_stats.setdefault((model_id, strategy), {"total": 0, "games": 0})
                gs["total"] += group["hit_result"].get("front_hit_count", 0)
                gs["games"] += 1
                entries.append((
                    model_id, strategy, label,
                    set(group.get("front_balls", [])),
                ))

        for i in range(len(entries)):
            mid_a, strat_a, label_a, front_a = entries[i]
            for j in range(i + 1, len(entries)):
                mid_b, strat_b, label_b, front_b = entries[j]
                if mid_a == mid_b and strat_a == strat_b:
                    continue
                key_a = (mid_a, strat_a)
                key_b = (mid_b, strat_b)
                key = tuple(sorted([key_a, key_b]))
                side_a_hits = len(front_a & actual_front)
                side_b_hits = len(front_b & actual_front)
                front_hits = len((front_a | front_b) & actual_front)
                s = stats.get(key)
                if s is None:
                    s = stats[key] = {
                        "keys": key,
                        "labels": {key_a: label_a, key_b: label_b},
                        "front_count": 0, "max_front": 0, "max_single": 0,
                        "front_total": 0, "games": 0,
                    }
                s["games"] += 1
                s["front_total"] += front_hits
                s["max_front"] = max(s["max_front"], front_hits)
                s["max_single"] = max(s["max_single"], side_a_hits, side_b_hits)
                if front_hits >= front_threshold:
                    s["front_count"] += 1

    rows = sorted(
        stats.values(),
        key=lambda s: (
            -s["front_count"], -s["max_front"], -s["max_single"],
            -(s["front_total"] / max(s["games"], 1)),
            s["labels"].get(s["keys"][0], ""),
            s["labels"].get(s["keys"][1], ""),
        ),
    )
    # 每个「模型+策略」最多出现 2 次、每个模型最多出现 4 次，避免同一强组霸榜
    top = _pick_top_combos([r for r in rows if r["front_count"] > 0], limit)
    if not top:
        return (f'<p style="color:#94a3b8;font-size:11px;padding:10px">'
                f'(暂无组合单期前区命中达到 {front_threshold} 球)</p>')

    def _mini(group, key):
        if not group:
            return '<span style="color:#94a3b8">暂无最新预测</span>'
        fronts = " ".join(group.get("front_balls", []))
        gs = group_stats.get(key)
        stat = f'<span style="color:#94a3b8">（{gs["total"]}球/{gs["games"]}期）</span>' if gs else ""
        return f'<span style="color:#ef4444">前 {fronts}</span>{stat}'

    target_period = (pred or {}).get("target_period", "")
    target_text = f"第 {target_period} 期" if target_period else "最新一期"

    cell = "padding:5px 6px;font-size:10px;line-height:1.5;"
    head = "padding:5px 6px;color:#64748b;font-size:10px;font-weight:600;background:#f8fafc;"
    body = ""
    for i, r in enumerate(top):
        bg = _row_bg(i)
        # 组内按各自命中总球数降序，球数高的排上方
        ordered = sorted(
            r["keys"],
            key=lambda k: (-group_stats.get(k, {}).get("total", 0), r["labels"].get(k, "")),
        )
        blocks = ""
        for idx, key in enumerate(ordered):
            label = r["labels"].get(key, "—")
            mini = _mini(current.get(key), key)
            prefix = "+ " if idx else ""
            margin = "margin-top:2px;" if idx else ""
            blocks += f'''
            <div style="font-weight:600;color:#0f172a;white-space:nowrap;{margin}">{prefix}{label}<span style="margin-left:5px;font-weight:400">{mini}</span></div>'''
        body += f'''
        <tr style="background:{bg}">
          <td style="{cell}text-align:center;font-weight:700">{_medal(i)}</td>
          <td style="{cell}">{blocks}</td>
          <td style="{cell}text-align:center;color:#475569">{r["front_count"]}次</td>
          <td style="{cell}text-align:center;color:#475569">{r["max_front"]}球</td>
          <td style="{cell}text-align:center;color:#475569">{r["max_single"]}球</td>
        </tr>'''

    return f'''
    <div style="font-size:10px;color:#94a3b8;margin-bottom:6px">
      两两合并号码并去重，单期前区总球数 ≥{front_threshold} 计 1 次 · 按次数/去重最高/单个模型最高排序取 Top {limit} · 每个模型+策略最多出现 2 次、每个模型最多出现 4 次 · 每行一组，号码仅显示{target_text}前区未开奖预测，括号内为该组自身历史前区命中/期数
    </div>
    <table style="width:100%;border-collapse:collapse;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden">
      <thead><tr style="background:#f8fafc">
        <th style="{head}text-align:center">#</th>
        <th style="{head}text-align:left">组合与前区预测</th>
        <th style="{head}text-align:center">前区总球数≥{front_threshold}</th>
        <th style="{head}text-align:center">前区去重最高</th>
        <th style="{head}text-align:center">单个模型最高</th>
      </tr></thead>
      <tbody>{body}</tbody>
    </table>'''


def _build_prize_combo_html(hist, pred=None, limit=5, threshold=3):
    """最奖组合 — 两两合并两个「模型+策略」号码并去重，
    单期总命中 ≥threshold 参与入选，按 ≥5次数/≥4次数/去重最高取 Top N。
    """
    records = hist.get("predictions_history", []) if hist else []
    if not records:
        return '<p style="color:#94a3b8;font-size:11px;padding:10px">(暂无命中记录)</p>'

    current = {}
    if pred:
        for model in pred.get("models", []):
            for group in model.get("predictions", []):
                current[(model.get("model_id"), group.get("strategy"))] = group
    group_map = _build_group_map(pred)

    stats = {}
    group_stats = {}  # (model_id, strategy) -> 该组自身历史总命中 / 期数
    for rec in records:
        actual = rec.get("actual_result") or {}
        actual_front = set(actual.get("front_balls", []))
        actual_back = set(actual.get("back_balls", []))

        entries = []
        for model in rec.get("models", []):
            model_id = model.get("model_id", "")
            model_name = model.get("model_name", "—")
            for group in model.get("predictions", []):
                hr = group.get("hit_result")
                if not hr:
                    continue
                strategy = group.get("strategy", "—")
                gid = group_map.get(model_id, {}).get(strategy)
                short = _short_model_name(model_id, model_name)
                label = f"{short}·{gid}" if gid else f"{short}·{strategy}"
                gs = group_stats.setdefault((model_id, strategy), {"total": 0, "games": 0})
                gs["total"] += hr.get("total_hits", 0)
                gs["games"] += 1
                entries.append((
                    model_id, strategy, label,
                    set(group.get("front_balls", [])),
                    set(group.get("back_balls", [])),
                ))

        for i in range(len(entries)):
            mid_a, strat_a, label_a, front_a, back_a = entries[i]
            for j in range(i + 1, len(entries)):
                mid_b, strat_b, label_b, front_b, back_b = entries[j]
                if mid_a == mid_b and strat_a == strat_b:
                    continue
                key_a = (mid_a, strat_a)
                key_b = (mid_b, strat_b)
                key = tuple(sorted([key_a, key_b]))
                front_hits = len((front_a | front_b) & actual_front)
                back_hits = len((back_a | back_b) & actual_back)
                total_hits = front_hits + back_hits
                s = stats.get(key)
                if s is None:
                    s = stats[key] = {
                        "keys": key,
                        "labels": {key_a: label_a, key_b: label_b},
                        "count": 0, "ge4": 0, "ge5": 0, "max_total": 0,
                        "total_hits": 0, "games": 0,
                    }
                s["games"] += 1
                s["total_hits"] += total_hits
                s["max_total"] = max(s["max_total"], total_hits)
                if total_hits >= threshold:
                    s["count"] += 1
                if total_hits >= 4:
                    s["ge4"] += 1
                if total_hits >= 5:
                    s["ge5"] += 1

    # 排序：≥5次数 → ≥4次数 → 去重最高（均降序）
    rows = sorted(
        stats.values(),
        key=lambda s: (
            -s["ge5"],
            -s["ge4"],
            -s["max_total"],
            s["labels"].get(s["keys"][0], ""),
            s["labels"].get(s["keys"][1], ""),
        ),
    )
    # 每个「模型+策略」最多出现 2 次、每个模型最多出现 4 次，避免同一强组霸榜
    top = _pick_top_combos([r for r in rows if r["count"] > 0], limit)
    if not top:
        return (f'<p style="color:#94a3b8;font-size:11px;padding:10px">'
                f'(暂无组合单期总命中达到 {threshold} 球)</p>')

    def _mini(group, key, other_group=None):
        if not group:
            return '<span style="color:#94a3b8">暂无最新预测</span>'
        gf = set(group.get("front_balls", []))
        gb = set(group.get("back_balls", []))
        of = set(other_group.get("front_balls", [])) if other_group else set()
        ob = set(other_group.get("back_balls", [])) if other_group else set()
        # 红区整体在前（与对方相同的号码优先），蓝球整体放在红区之后
        front = sorted(gf & of) + sorted(gf - of)
        back = sorted(gb & ob) + sorted(gb - ob)
        front_html = (f'<span style="color:#ef4444">{" ".join(front)}</span>'
                      if front else "")
        back_html = (f'<span style="color:#3b82f6">{" ".join(back)}</span>'
                     if back else "")
        if front_html and back_html:
            nums = f'{front_html} <span style="color:#94a3b8">|</span> {back_html}'
        else:
            nums = front_html or back_html
        gs = group_stats.get(key)
        stat = f'<span style="color:#94a3b8">（{gs["total"]}球/{gs["games"]}期）</span>' if gs else ""
        return f'{nums}{stat}'

    target_period = (pred or {}).get("target_period", "")
    target_text = f"第 {target_period} 期" if target_period else "最新一期"

    cell = "padding:4px 5px;font-size:10px;line-height:1.4;"
    head = "padding:4px 5px;color:#64748b;font-size:10px;font-weight:600;background:#f8fafc;white-space:nowrap;"
    # 统一标签列宽度，使所有行的号码竖直对齐
    def _label_px(s):
        return sum(10 if ord(ch) > 0x2E80 else 6 for ch in s)
    label_w = max(
        (_label_px(r["labels"].get(k, "—")) for r in top for k in r["keys"]),
        default=40,
    ) + 10
    body = ""
    for i, r in enumerate(top):
        bg = _row_bg(i)
        # 组内按各自命中总球数降序，球数高的排上方
        ordered = sorted(
            r["keys"],
            key=lambda k: (-group_stats.get(k, {}).get("total", 0), r["labels"].get(k, "")),
        )
        row_html = ""
        for idx, key in enumerate(ordered):
            label = r["labels"].get(key, "—")
            other_key = ordered[1 - idx] if len(ordered) > 1 else None
            mini = _mini(current.get(key), key,
                         current.get(other_key) if other_key else None)
            top_pad = "padding-top:2px;" if idx else ""
            row_html += f'''
              <tr>
                <td style="{top_pad}width:{label_w}px;padding-right:8px;font-weight:600;color:#0f172a;white-space:nowrap;vertical-align:top">{label}</td>
                <td style="{top_pad}font-weight:400;white-space:nowrap;vertical-align:top">{mini}</td>
              </tr>'''
        blocks = f'<table style="border-collapse:collapse;width:100%;table-layout:fixed">{row_html}</table>'
        body += f'''
        <tr style="background:{bg}">
          <td style="{cell}text-align:center;font-weight:700;vertical-align:middle">{_medal(i)}</td>
          <td style="{cell}vertical-align:middle">{blocks}</td>
          <td style="{cell}text-align:center;color:#475569;vertical-align:middle;white-space:nowrap">{r["ge5"]}次</td>
          <td style="{cell}text-align:center;color:#475569;vertical-align:middle;white-space:nowrap">{r["ge4"]}次</td>
          <td style="{cell}text-align:center;color:#475569;vertical-align:middle;white-space:nowrap">{r["max_total"]}球</td>
        </tr>'''

    return f'''
    <div style="font-size:10px;color:#94a3b8;margin-bottom:6px">
      两两合并去重 · Top {limit} · 号码为{target_text}预测
    </div>
    <table style="width:100%;border-collapse:collapse;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden">
      <thead><tr style="background:#f8fafc">
        <th style="{head}text-align:center">#</th>
        <th style="{head}text-align:left">组合与预测</th>
        <th style="{head}text-align:center">≥5次数</th>
        <th style="{head}text-align:center">≥4次数</th>
        <th style="{head}text-align:center">去重最高</th>
      </tr></thead>
      <tbody>{body}</tbody>
    </table>'''


# ==================== 胆拖组合（前区 4胆4托 + 后区 1胆4托） ====================

DAN_TUO_FRONT_DAN = 4
DAN_TUO_FRONT_TUO = 4
DAN_TUO_BACK_DAN = 1
DAN_TUO_BACK_TUO = 4

# 选号评分窗口与权重：全量数据(7) : 近 10 期数据(3)
DAN_TUO_RECENT_PERIODS = 10
DAN_TUO_FULL_WEIGHT = 7
DAN_TUO_RECENT_WEIGHT = 3

# 胆拖组合的 ≥5/≥6 次数与奖金总和从该期开始累计（不再统计此前历史）
DAN_TUO_STATS_START_PERIOD = "26148"


def _num_masks_over_draws(draws, pool_size, key):
    """每个号码在历史开奖中的出现位图（第 i 位 = 第 i 期命中）。"""
    masks = {f"{i:02d}": 0 for i in range(1, pool_size + 1)}
    for di, draw in enumerate(draws):
        bit = 1 << di
        for b in draw.get(key, []):
            if b in masks:
                masks[b] |= bit
    return masks


def _recent_ball_freq(draws, key, periods=DAN_TUO_RECENT_PERIODS):
    """近期（默认近 10 期）开奖中各号码出现次数，用于候选池补足。"""
    freq = {}
    for draw in draws[:periods]:
        for b in draw.get(key, []):
            freq[b] = freq.get(b, 0) + 1
    return freq


def _recent_window_mask(draw_count):
    """最新在前的开奖列表中，最近 10 期的期号位图。"""
    return (1 << min(DAN_TUO_RECENT_PERIODS, draw_count)) - 1


def _subset_exact_hit_masks(nums, num_masks, all_mask):
    """给定最多 4 个号码，返回恰好命中 0..len(nums) 个号码的期号位图列表。"""
    n = len(nums)
    states = [all_mask] + [0] * n
    processed = 0
    for b in nums:
        m = num_masks.get(b, 0)
        not_m = all_mask ^ m
        nxt = [0] * (n + 1)
        for k in range(processed + 1):
            nxt[k] |= states[k] & not_m
            nxt[k + 1] |= states[k] & m
        states = nxt
        processed += 1
    return states


def _model_history_freq(model_id, records, key):
    """该模型历史预测中各号码出现的期数（每期去重）。"""
    freq = {}
    for rec in records:
        for m in rec.get("models", []):
            if m.get("model_id") != model_id:
                continue
            seen = set()
            for g in m.get("predictions", []):
                seen.update(g.get(f"{key}_balls", []))
            for b in seen:
                freq[b] = freq.get(b, 0) + 1
    return freq


def _dan_tuo_pools(model, records, recent_front, recent_back):
    """构造模型的胆拖候选池：前区至少 8 个，后区恰好 5 个。

    优先使用该模型本期预测过的号码；不足时按模型历史预测频次、近期开奖
    频次依次补足（后区超过 5 个时按同样优先级保留前 5 个）。
    """
    model_id = model.get("model_id", "")
    groups = model.get("predictions", [])
    pools = []
    for key, pool_size, recent, target in (
        ("front", 35, recent_front, DAN_TUO_FRONT_DAN + DAN_TUO_FRONT_TUO),
        ("back", 12, recent_back, DAN_TUO_BACK_DAN + DAN_TUO_BACK_TUO),
    ):
        cur_freq = {}
        for g in groups:
            for b in set(g.get(f"{key}_balls", [])):
                cur_freq[b] = cur_freq.get(b, 0) + 1
        hist_freq = _model_history_freq(model_id, records, key)

        def rank(b):
            return (-cur_freq.get(b, 0), -hist_freq.get(b, 0),
                    -recent.get(b, 0), int(b))

        pool = set(cur_freq)
        if len(pool) < target:
            extras = [f"{i:02d}" for i in range(1, pool_size + 1)
                      if f"{i:02d}" not in pool]
            extras.sort(key=rank)
            pool.update(extras[:target - len(pool)])
        if key == "back" and len(pool) > target:
            pool = set(sorted(pool, key=rank)[:target])
        pools.append(sorted(pool, key=int))
    return pools[0], pools[1]


def _select_dan_tuo_combo(model, records, draws, front_masks, back_masks,
                          all_mask, recent_mask, recent_front, recent_back):
    """为单个模型穷举前区 4 胆 4 托 + 后区 1 胆 4 托。

    以历史开奖回测打分：全量数据权重 7 + 近 10 期权重 3，
    按 加权≥6球次数 → 加权≥5球次数 → 加权≥4球次数 最大化选取。
    """
    front_pool, back_pool = _dan_tuo_pools(
        model, records, recent_front, recent_back
    )
    need_front = DAN_TUO_FRONT_DAN + DAN_TUO_FRONT_TUO
    need_back = DAN_TUO_BACK_DAN + DAN_TUO_BACK_TUO
    if len(front_pool) < need_front or len(back_pool) < need_back:
        return None

    # 前区：所有 4 码组合 → 恰好命中 0..4 球的期号位图
    pos = {b: i for i, b in enumerate(front_pool)}
    front_subs = []
    for combo in combinations(front_pool, DAN_TUO_FRONT_DAN):
        bits = 0
        for b in combo:
            bits |= 1 << pos[b]
        exact = _subset_exact_hit_masks(combo, front_masks, all_mask)
        front_subs.append((bits, combo, exact))

    # 后区：5 个候选里任选 1 个作胆、其余 4 个作托 → 命中 0/1/2 球位图
    back_options = []
    for back_dan in back_pool:
        dan_mask = back_masks.get(back_dan, 0)
        tuo_mask = 0
        for b in back_pool:
            if b != back_dan:
                tuo_mask |= back_masks.get(b, 0)
        back2 = dan_mask & tuo_mask
        back1 = (dan_mask & (all_mask ^ tuo_mask)) | ((all_mask ^ dan_mask) & tuo_mask)
        back0 = (all_mask ^ dan_mask) & (all_mask ^ tuo_mask)
        back_options.append((back_dan, back0, back1, back2))

    best = None
    for dan_bits, dan_combo, dan_exact in front_subs:
        d4, d3, d2, d1 = dan_exact[4], dan_exact[3], dan_exact[2], dan_exact[1]
        for tuo_bits, tuo_combo, tuo_exact in front_subs:
            if dan_bits & tuo_bits:
                continue
            tuo_any = all_mask ^ tuo_exact[0]
            f5 = d4 & tuo_any
            f4 = d4 | (d3 & tuo_any)
            f3 = d4 | d3 | (d2 & tuo_any)
            f2 = d4 | d3 | d2 | (d1 & tuo_any)
            for back_dan, b0, b1, b2 in back_options:
                m6 = (b1 & f5) | (b2 & f4)
                m5 = (b0 & f5) | (b1 & f4) | (b2 & f3)
                m4 = (b0 & f4) | (b1 & f3) | (b2 & f2)
                w6 = (DAN_TUO_FULL_WEIGHT * m6.bit_count()
                      + DAN_TUO_RECENT_WEIGHT * (m6 & recent_mask).bit_count())
                w5 = (DAN_TUO_FULL_WEIGHT * m5.bit_count()
                      + DAN_TUO_RECENT_WEIGHT * (m5 & recent_mask).bit_count())
                w4 = (DAN_TUO_FULL_WEIGHT * m4.bit_count()
                      + DAN_TUO_RECENT_WEIGHT * (m4 & recent_mask).bit_count())
                score = (w6, w5, w4)
                if best is None or score > best[0]:
                    best = (score, sorted(dan_combo, key=int),
                            sorted(tuo_combo, key=int), back_dan)

    if best is None:
        return None
    _, front_dan, front_tuo, back_dan = best
    back_tuo = sorted((b for b in back_pool if b != back_dan), key=int)
    return {
        "model_id": model.get("model_id", ""),
        "model_name": model.get("model_name", "—"),
        "front_dan": front_dan,
        "front_tuo": front_tuo,
        "back_dan": [back_dan],
        "back_tuo": back_tuo,
    }


def _period_num(period):
    s = str(period or "")
    return int(s) if s.isdigit() else 0


def _score_dan_tuo_against_draw(pick, actual_front, actual_back):
    """单期胆拖对开奖结果：返回 (16 注最高总命中, 16 注总奖金)。"""
    actual_front = set(actual_front)
    actual_back = set(actual_back)
    dan_hit = len(set(pick["front_dan"]) & actual_front)
    back_dan_hit = 1 if pick["back_dan"][0] in actual_back else 0
    best_total = 0
    prize = 0
    for ft in pick["front_tuo"]:
        fh = dan_hit + (1 if ft in actual_front else 0)
        for bt in pick["back_tuo"]:
            bh = back_dan_hit + (1 if bt in actual_back else 0)
            prize += calculate_prize(fh, bh)
            best_total = max(best_total, fh + bh)
    return best_total, prize


def _dan_tuo_history_stats(records, draws):
    """统计起始期起各模型胆拖组合的 ≥4/≥5/≥6 次数与奖金总和。

    仅统计期号 >= DAN_TUO_STATS_START_PERIOD 且已开奖的归档记录；
    每期组合按该期归档预测且仅用该期之前开奖数据重新推算。
    """
    start = _period_num(DAN_TUO_STATS_START_PERIOD)
    stats = {}
    for rec in records:
        target_num = _period_num(rec.get("target_period"))
        if target_num < start:
            continue
        actual = rec.get("actual_result") or {}
        actual_front = actual.get("front_balls", [])
        actual_back = actual.get("back_balls", [])
        if not actual_front or not actual_back:
            continue

        prior_draws = [d for d in draws if _period_num(d.get("period")) < target_num]
        prior_records = [r for r in records
                         if _period_num(r.get("target_period")) < target_num]
        all_mask = (1 << len(prior_draws)) - 1
        recent_mask = _recent_window_mask(len(prior_draws))
        front_masks = _num_masks_over_draws(prior_draws, 35, "front_balls")
        back_masks = _num_masks_over_draws(prior_draws, 12, "back_balls")
        recent_front = _recent_ball_freq(prior_draws, "front_balls")
        recent_back = _recent_ball_freq(prior_draws, "back_balls")

        for model in rec.get("models", []):
            model_id = model.get("model_id") or model.get("model_name", "—")
            pick = _select_dan_tuo_combo(
                model, prior_records, prior_draws, front_masks, back_masks,
                all_mask, recent_mask, recent_front, recent_back,
            )
            if not pick:
                continue
            st = stats.setdefault(model_id, {
                "ge4": 0, "ge5": 0, "ge6": 0, "prize": 0, "games": 0,
            })
            best_total, prize = _score_dan_tuo_against_draw(
                pick, actual_front, actual_back
            )
            st["games"] += 1
            st["prize"] += prize
            if best_total >= 4:
                st["ge4"] += 1
            if best_total >= 5:
                st["ge5"] += 1
            if best_total >= 6:
                st["ge6"] += 1
    return stats


def _build_dan_tuo_combo_html(pred, hist, lh):
    """胆拖组合 — 每种模型推荐一组：前区 4 胆 4 托 + 后区 1 胆 4 托。"""
    models = (pred or {}).get("models", []) or []
    draws = (lh or {}).get("data", []) or []
    if not models:
        return '<p style="color:#94a3b8;font-size:11px;padding:10px">(暂无预测数据)</p>'
    if not draws:
        return '<p style="color:#94a3b8;font-size:11px;padding:10px">(暂无开奖历史，无法回测胆拖组合)</p>'

    records = (hist or {}).get("predictions_history", []) or []
    history_stats = _dan_tuo_history_stats(records, draws)
    all_mask = (1 << len(draws)) - 1
    recent_mask = _recent_window_mask(len(draws))
    front_masks = _num_masks_over_draws(draws, 35, "front_balls")
    back_masks = _num_masks_over_draws(draws, 12, "back_balls")
    recent_front = _recent_ball_freq(draws, "front_balls")
    recent_back = _recent_ball_freq(draws, "back_balls")

    results = []
    for order, model in enumerate(models):
        pick = _select_dan_tuo_combo(
            model, records, draws, front_masks, back_masks, all_mask,
            recent_mask, recent_front, recent_back,
        )
        if pick:
            st = history_stats.get(pick["model_id"], {})
            pick["ge6"] = st.get("ge6", 0)
            pick["ge5"] = st.get("ge5", 0)
            pick["ge4"] = st.get("ge4", 0)
            pick["prize"] = st.get("prize", 0)
            pick["order"] = order
            results.append(pick)
    if not results:
        return '<p style="color:#94a3b8;font-size:11px;padding:10px">(暂无可生成的胆拖组合)</p>'

    # 按 ≥6球次数 → ≥5球次数 → 奖金总和 降序，同分保持模型原顺序
    results.sort(key=lambda r: (-r["ge6"], -r["ge5"], -r["prize"], r["order"]))

    cell = "padding:4px 5px;font-size:10px;line-height:1.4;vertical-align:middle;"
    head = "padding:4px 5px;color:#64748b;font-size:10px;font-weight:600;background:#f8fafc;white-space:nowrap;"
    body = ""
    for i, r in enumerate(results):
        bg = _row_bg(i)
        fd = "".join(_ball(b, "front", size=16, font_size=8) for b in r["front_dan"])
        ft = "".join(_ball(b, "front", size=16, font_size=8) for b in r["front_tuo"])
        bd = "".join(_ball(b, "back", size=16, font_size=8) for b in r["back_dan"])
        bt = "".join(_ball(b, "back", size=16, font_size=8) for b in r["back_tuo"])
        label = _short_model_name(r["model_id"], r["model_name"])
        prize_color = "#059669" if r["prize"] > 0 else "#94a3b8"
        body += f'''
        <tr style="background:{bg}">
          <td style="{cell}font-weight:700;color:#0f172a;white-space:nowrap">{label}</td>
          <td style="{cell}white-space:nowrap">{fd}</td>
          <td style="{cell}white-space:nowrap">{ft}</td>
          <td style="{cell}white-space:nowrap">{bd}</td>
          <td style="{cell}white-space:nowrap">{bt}</td>
          <td style="{cell}text-align:center;color:{prize_color};font-weight:700;white-space:nowrap">¥{r["prize"]:,}</td>
          <td style="{cell}text-align:center;color:#475569;white-space:nowrap">{r["ge5"]}次</td>
          <td style="{cell}text-align:center;color:#059669;font-weight:700;white-space:nowrap">{r["ge6"]}次</td>
        </tr>'''

    return f'''
    <div style="font-size:10px;color:#94a3b8;margin-bottom:6px;line-height:1.5">
      每模型一组 · 前区 4 胆 4 托 + 后区 1 胆 4 托（共 16 注）· 号码取自该模型本期预测（不足按历史预测/近10期开奖补足）· 选号评分按 全量数据:近10期 = {DAN_TUO_FULL_WEIGHT}:{DAN_TUO_RECENT_WEIGHT} 加权（≥6→≥5→≥4球次数）· ≥5球/≥6球次数与奖金总和自第 {DAN_TUO_STATS_START_PERIOD} 期起累计（不再统计此前历史）· 奖金按 16 注逐注累计（一/二等奖按 500万/10万估算）· 按 ≥6球次数 → ≥5球次数 → 奖金总和 降序
    </div>
    <table style="width:100%;border-collapse:collapse;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden">
      <thead><tr style="background:#f8fafc">
        <th style="{head}text-align:left">模型</th>
        <th style="{head}text-align:left">前区胆</th>
        <th style="{head}text-align:left">前区拖</th>
        <th style="{head}text-align:left">后区胆</th>
        <th style="{head}text-align:left">后区拖</th>
        <th style="{head}text-align:center">奖金总和</th>
        <th style="{head}text-align:center">≥5球</th>
        <th style="{head}text-align:center">≥6球</th>
      </tr></thead>
      <tbody>{body}</tbody>
    </table>'''


def _build_latest_ranking_html(hist, limit=10):
    """最新一期命中排行 Top N（仅表格）"""
    records = hist.get("predictions_history", []) if hist else []
    if not records:
        return '<p style="color:#94a3b8;font-size:11px;padding:10px">(暂无命中记录)</p>'

    stats = _collect_ranking_stats(records)
    cell = "padding:4px 6px;font-size:11px;line-height:1.5;"
    head = "padding:4px 6px;color:#64748b;font-size:10px;font-weight:600;background:#f8fafc;"

    # 按 总命中球数 → 后区命中数 → 前区命中数 排序
    latest_arr = [s for s in stats.values() if s["current"] > 0]
    latest_arr.sort(
        key=lambda x: (x["current"], x["backHit"], x["currentFront"]),
        reverse=True,
    )
    latest_top = latest_arr[:limit]

    rows = ""
    for i, r in enumerate(latest_top):
        bg = _row_bg(i)
        rows += f'''
        <tr style="background:{bg}">
          <td style="{cell}text-align:center;font-weight:700">{_medal(i)}</td>
          <td style="{cell}font-weight:600;color:#0f172a">{r["model"]}</td>
          <td style="{cell}color:#475569">{r["strategy"]}</td>
          <td style="{cell}color:#2563eb;font-family:monospace">{r["frontHits"]}</td>
          <td style="{cell}color:#3b82f6;font-family:monospace">{r["backHits"]}</td>
        </tr>'''

    return f'''
    <table style="width:100%;border-collapse:collapse;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;margin-bottom:12px">
      <thead><tr style="background:#f8fafc">
        <th style="{head}text-align:center">#</th>
        <th style="{head}text-align:left">模型</th>
        <th style="{head}text-align:left">策略</th>
        <th style="{head}text-align:left">命中前区</th>
        <th style="{head}text-align:left">命中后区</th>
      </tr></thead>
      <tbody>{rows}</tbody>
    </table>'''


# ==================== 模型去重命中趋势（折线图） ====================

# 折线配色（按近 10 期去重总和排名 1-5）
_TREND_COLORS = ["#ef4444", "#3b82f6", "#10b981", "#f59e0b", "#8b5cf6"]

# 5x7 点阵数字（仅用于图内坐标轴文字，不依赖系统字体/第三方库）
_DIGIT_FONT = {
    "0": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "10000", "11110", "00001", "00001", "11110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
}


def _hex_rgb(color):
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


class _Canvas:
    """极简 RGB 画布 + 纯标准库 PNG 编码。

    邮件客户端对 SVG / CSS transform 支持不一致，内嵌 PNG（CID）兼容性最好。
    """

    def __init__(self, w, h, bg=(255, 255, 255)):
        self.w = w
        self.h = h
        self.buf = bytearray(bytes(bg) * (w * h))

    def px(self, x, y, color):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.buf[i] = color[0]
            self.buf[i + 1] = color[1]
            self.buf[i + 2] = color[2]

    def rect(self, x, y, w, h, color):
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                self.px(xx, yy, color)

    def disc(self, cx, cy, r, color):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if dx * dx + dy * dy <= r * r:
                    self.px(cx + dx, cy + dy, color)

    def hline(self, x0, x1, y, color):
        for x in range(x0, x1 + 1):
            self.px(x, y, color)

    def line(self, x0, y0, x1, y1, color, thickness=5):
        steps = max(abs(x1 - x0), abs(y1 - y0))
        r = max(1, thickness // 2)
        if steps == 0:
            self.disc(x0, y0, r, color)
            return
        for s in range(steps + 1):
            t = s / steps
            self.disc(round(x0 + (x1 - x0) * t), round(y0 + (y1 - y0) * t), r, color)

    def text(self, x, y, text, color, scale=2):
        cx = x
        for ch in str(text):
            pattern = _DIGIT_FONT.get(ch)
            if pattern:
                for ry, row in enumerate(pattern):
                    for rx, bit in enumerate(row):
                        if bit == "1":
                            self.rect(cx + rx * scale, y + ry * scale, scale, scale, color)
            cx += 6 * scale

    def png(self):
        stride = self.w * 3
        raw = bytearray()
        for y in range(self.h):
            raw.append(0)  # filter type: none
            raw += self.buf[y * stride:(y + 1) * stride]

        def chunk(tag, data):
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff))

        ihdr = struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def _collect_strategy_trend(hist, periods=10, top_n=3):
    """每期每个「模型+策略」：该组号码对当期开奖的命中球数（前区+后区）。

    返回 (期号列表[旧→新], 系列列表)。系列按近 N 期命中总和降序取前 top_n，
    某期该策略无记录时值为 None（折线在该处断开）。
    """
    records = list((hist or {}).get("predictions_history") or [])[:periods]
    if len(records) < 2:
        return [], []

    chronological = list(reversed(records))  # 旧 → 新，便于作图
    period_labels = [str(r.get("target_period", "")) for r in chronological]
    names, values = {}, {}

    for rec in chronological:
        p = str(rec.get("target_period", ""))
        actual = rec.get("actual_result") or {}
        actual_front = set(actual.get("front_balls") or [])
        actual_back = set(actual.get("back_balls") or [])
        for m in rec.get("models") or []:
            mid = m.get("model_id") or m.get("model_name") or "?"
            mname = m.get("model_name") or mid
            for g in m.get("predictions") or []:
                strategy = g.get("strategy") or "—"
                key = (mid, strategy)
                names.setdefault(key, f"{_short_model_name(mid, mname)}·{strategy}")
                hr = g.get("hit_result") or {}
                total = hr.get("total_hits")
                if total is None:  # 兜底：直接按号码计算
                    total = (len(set(g.get("front_balls") or []) & actual_front)
                             + len(set(g.get("back_balls") or []) & actual_back))
                values.setdefault(key, {})[p] = total

    ranked = sorted(
        values,
        key=lambda key: (-sum(values[key].values()), names.get(key, "")),
    )[:top_n]

    series = []
    for i, key in enumerate(ranked):
        vals = [values[key].get(p) for p in period_labels]
        series.append({
            "model_id": key[0],
            "strategy": key[1],
            "name": names.get(key, "—"),
            "values": vals,
            "total": sum(v for v in vals if v is not None),
            "color": _TREND_COLORS[i % len(_TREND_COLORS)],
        })
    return period_labels, series


def _render_trend_png(period_labels, series, scale=2):
    """绘制折线图 PNG。逻辑尺寸 540×190，按 scale 超采样保证清晰度。"""
    w, h = 540, 190
    cv = _Canvas(w * scale, h * scale)
    left, right, top, bottom = 28, w - 20, 10, h - 30
    n = len(period_labels)
    y_max = max(4, max((v for s in series for v in s["values"] if v is not None), default=0))
    grid_vals = sorted({0, y_max // 2, y_max})

    def x_at(i):
        return left + (right - left) * i / (n - 1)

    def y_at(v):
        return bottom - (v / y_max) * (bottom - top)

    grid_color, axis_color, label_color = _hex_rgb("#e2e8f0"), _hex_rgb("#cbd5e1"), _hex_rgb("#94a3b8")

    # 横向网格线 + 纵轴刻度
    for gv in grid_vals:
        gy = round(y_at(gv) * scale)
        cv.hline(left * scale, right * scale, gy, axis_color if gv == 0 else grid_color)
        txt = str(gv)
        tw = (len(txt) * 6 - 1) * scale
        cv.text((left - 5) * scale - tw, gy - 7 * scale // 2 - scale, txt, label_color, scale)

    # 折线（缺失期断开）
    for s in series:
        color = _hex_rgb(s["color"])
        pts = [(round(x_at(i) * scale), None if v is None else round(y_at(v) * scale))
               for i, v in enumerate(s["values"])]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if y0 is None or y1 is None:
                continue
            cv.line(x0, y0, x1, y1, color, thickness=2 * scale)
        for x, y in pts:
            if y is None:
                continue
            cv.disc(x, y, 4 * scale, (255, 255, 255))  # 白色描边，避免线条交汇处糊成一片
            cv.disc(x, y, 3 * scale, color)

    # 横轴期号（后三位，节省空间）
    for i, label in enumerate(period_labels):
        txt = str(label)[-3:]
        tw = (len(txt) * 6 - 1) * scale
        cv.text(round(x_at(i) * scale) - tw // 2, (bottom + 10) * scale, txt, label_color, scale)

    return cv.png()


def _build_trend_chart_html(hist, periods=10, top_n=3, inline_images=None,
                            cid="model-trend-chart"):
    """模型+策略命中趋势折线图（Top 3 模型+策略 × 近 10 期）。

    inline_images 为 None 时使用 data URI（便于预览/测试）；否则写入
    inline_images 列表并使用 CID 引用，由邮件发送层内嵌。
    """
    labels, series = _collect_strategy_trend(hist, periods, top_n)
    if len(labels) < 2 or not series:
        return '<p style="color:#94a3b8;font-size:11px;padding:10px">(暂无足够的命中记录)</p>'

    png = _render_trend_png(labels, series)
    if inline_images is None:
        src = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    else:
        src = f"cid:{cid}"
        inline_images.append({
            "cid": cid, "data": png,
            "filename": "model-trend.png", "mime": "image/png",
        })

    legend = ""
    for s in series:
        legend += (
            f'<span style="display:inline-block;margin:0 10px 4px 0;font-size:10px;'
            f'color:#475569;white-space:nowrap">'
            f'<span style="display:inline-block;width:8px;height:8px;border-radius:2px;'
            f'background:{s["color"]};margin-right:4px;vertical-align:middle"></span>'
            f'{s["name"]} <b style="color:#0f172a">{s["total"]}</b>球</span>'
        )

    return f'''
    <div style="font-size:10px;color:#94a3b8;margin-bottom:6px;line-height:1.5">
      每个「模型+策略」单期命中球数（前区+后区）· 近 {len(labels)} 期
      （横轴为各期期号后三位）· 按命中总和取 Top {len(series)}
    </div>
    <div style="text-align:center;margin-bottom:6px">
      <img src="{src}" width="540" height="190" alt="模型+策略命中趋势折线图"
           style="display:inline-block;width:540px;max-width:100%;height:auto;border:1px solid #e2e8f0;border-radius:8px">
    </div>
    <div style="margin-bottom:10px">{legend}</div>'''


def build_html_digest(data, warnings, generated_at, commit_info=None, inline_images=None):
    """
    构建 HTML 邮件正文。

    参数:
        data: load_data() 返回的 3 个数据源
        warnings: validate_data() 返回的警告列表
        generated_at: 生成时间字符串
        commit_info: 可选，push 通知的提交信息 dict，含 author / message / files / stat
        inline_images: 可选列表，预留给内嵌图片（当前正文已无内嵌图片，保留以兼容调用方）
    """
    lh = data.get("lottery_history") or {}
    pred = data.get("ai_predictions") or {}
    hist = data.get("hit_history") or {}
    latest = lh.get("data", [{}])[0] if lh.get("data") else {}
    nd = lh.get("next_draw", {})
    latest_period = latest.get("period", "")
    next_period = nd.get("next_period", "")

    # 邮件类型（决定 subtitle 和 footer）
    is_push = commit_info is not None
    subtitle = "项目更新通知" if is_push else "每日汇总"

    # 警告
    warn_html = ""
    if warnings:
        items = "".join(f'<li style="font-size:11px;color:#d97706;padding:1px 0">{w}</li>' for w in warnings)
        warn_html = f'<div style="background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:9px 12px;margin-bottom:12px"><ul style="margin:0;padding-left:18px">{items}</ul></div>'

    # 提交信息（仅 push 通知）
    commit_html = ""
    if is_push:
        author = commit_info.get("author", "unknown")
        msg = commit_info.get("message", "")
        files = commit_info.get("files", [])
        files_html = ""
        if files:
            items = "".join(f'<li style="font-size:10px;color:#475569;padding:1px 0">{f}</li>' for f in files)
            files_html = f'<ul style="margin:6px 0 0;padding-left:18px">{items}</ul>'
        commit_html = f'''
        {_SECTION.format("📦 提交信息")}
        <table style="width:100%;border-collapse:collapse;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden">
          <tr><td style="padding:10px 12px">
            <div style="font-size:11px;color:#475569;margin-bottom:3px"><span style="color:#94a3b8">作者</span> {author}</div>
            <div style="font-size:12px;font-weight:600;color:#0f172a">{msg}</div>
            {files_html}
          </td></tr>
        </table>'''

    # Footer
    footer_text = (
        '本邮件由 GitHub Actions 自动推送'
        if is_push else
        '本邮件由自动系统生成 · 彩票预测仅供娱乐参考，不构成投资建议'
    )

    html = f'''
    <div style="max-width:600px;margin:0 auto;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;background:#ffffff;padding:0;color:#0f172a">
      <div style="background:linear-gradient(135deg,#eff6ff,#e0f2fe);padding:20px 18px;text-align:center;border-bottom:1px solid #dbeafe;border-radius:12px 12px 0 0">
        <div style="font-size:22px;margin-bottom:2px">🎯</div>
        <h1 style="color:#0f172a;font-size:18px;font-weight:700;margin:0;letter-spacing:-0.3px">大乐透 AI 预测</h1>
        <p style="color:#475569;font-size:11px;margin:4px 0 0">{subtitle} · {generated_at}</p>
      </div>
      <div style="padding:16px 18px">
        {warn_html}
        {commit_html}
        {_SECTION.format("🏆 最新开奖")}
        {_build_latest_draw_html(latest, nd)}
        {_SECTION.format("🏆 最新一期 Top 8")}
        {_build_latest_ranking_html(hist, limit=8)}
        {_SECTION.format("💰 最奖排序 Top 5")}
        {_build_prize_ranking_html(hist, pred, limit=5)}
        {_SECTION.format("🏅 最奖组合 Top 5")}
        {_build_prize_combo_html(hist, pred, limit=5)}
        {_SECTION.format("🎯 胆拖组合")}
        {_build_dan_tuo_combo_html(pred, hist, lh)}
        {_SECTION.format("🤖 AI 全部预测")}
        {_build_predictions_html(pred, latest_period, next_period, hist)}
      </div>
      <div style="background:#f8fafc;padding:12px 18px;text-align:center;border-top:1px solid #e2e8f0;border-radius:0 0 12px 12px">
        <p style="font-size:10px;color:#94a3b8;margin:0;line-height:1.6">
          {footer_text}<br>
          <a href="https://github.com/zigzag264/happy7" style="color:#3b82f6;text-decoration:none">happy7</a>
        </p>
      </div>
    </div>'''
    return html