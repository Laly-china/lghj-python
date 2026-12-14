# -*- coding: utf-8 -*-
"""components.py —— 共享 UI 组件（同花顺风格）

- 颜色体系：中国证券惯例「涨红跌绿」，深色终端底
- 图表：Apache ECharts（st.echarts_chart 原生渲染），K线/分时/预测三类 option 构造
- 表格：pandas Styler 仅用于着色（格式化交给 column_config）
"""

from __future__ import annotations

import html as html_lib
import json
import math
import time

import pandas as pd
import streamlit as st

# 涨红跌绿（浅色主题：白底上取加深变体保证对比度）
UP = "#E64545"        # 涨（同花顺红）
DOWN = "#00A67D"      # 跌
FLAT = "#6B7280"      # 平
AVG_LINE = "#D48806"  # 分时均价线（THS 黄·加深）
TEXT = "#1F2328"
GRID = "#E2E5E9"
AXIS_LABEL = "#6B7280"


def require_login() -> None:
    """未登录则跳转独立登录页（登录/注册已移出侧栏）。"""
    if not st.session_state.get("token"):
        st.info("该功能需要登录，正在前往登录页…")
        st.switch_page("app_pages/登录-login.py")
        st.stop()


def up_down_color(v: float) -> str:
    """按数值符号取色。"""
    if v is None or pd.isna(v):
        return FLAT
    return UP if v > 0 else (DOWN if v < 0 else FLAT)


def fmt_signed(v: float, fmt: str = "{:+.2f}") -> str:
    try:
        return fmt.format(float(v))
    except (TypeError, ValueError):
        return "-"


def colorize_cells(styler: pd.io.formats.style.Styler, columns: list[str]) -> pd.io.formats.style.Styler:
    """对指定数值列按符号着字色（涨红跌绿）。"""
    for col in columns:
        if col in styler.data.columns:
            styler = styler.map(
                lambda v, c=col: f"color: {up_down_color(v)}" if pd.notna(v) else None,
                subset=[col],
            )
    return styler


def quote_header(quote: dict | None, symbol: str) -> None:
    """个股行情头部：名称/现价/涨跌额/涨跌幅/今开/昨收/成交量（同花顺样式）。"""
    if not quote:
        st.caption(f"{symbol} · 暂无行情（非交易时段或代码不支持）")
        return
    change = float(quote.get("change") or 0)
    pct = float(quote.get("changePercent") or 0)
    c = up_down_color(change)
    arrow = "▲" if change > 0 else ("▼" if change < 0 else "—")
    title = st.container(horizontal=True, horizontal_alignment="left")
    st.markdown(
        f"<span style='font-size:15px;color:{TEXT}'>{quote.get('name', symbol)}　"
        f"<span style='font-size:12px;color:{AXIS_LABEL}'>{symbol}</span></span>",
        unsafe_allow_html=True,
    )
    price_col, chg_col, open_col, prev_col, vol_col = st.columns([1.2, 1, 0.8, 0.8, 1])
    with price_col:
        st.markdown(
            f"<span style='font-size:34px;font-weight:700;color:{c}'>"
            f"{float(quote.get('price') or 0):.2f}</span>",
            unsafe_allow_html=True,
        )
    with chg_col:
        st.markdown(
            f"<span style='font-size:18px;color:{c}'>{arrow} {fmt_signed(change)}　"
            f"{fmt_signed(pct, '{:+.2f}%')}</span>",
            unsafe_allow_html=True,
        )
    with open_col:
        st.markdown(f"今开 <span style='color:{TEXT}'>{_f(quote.get('open'))}</span>", unsafe_allow_html=True)
    with prev_col:
        st.markdown(f"昨收 <span style='color:{TEXT}'>{_f(quote.get('prevClose'))}</span>", unsafe_allow_html=True)
    with vol_col:
        st.markdown(f"成交量 <span style='color:{TEXT}'>{_vol(quote.get('volume'))}</span>", unsafe_allow_html=True)


def _f(v) -> str:
    try:
        return f"{float(v):.2f}"
    except (TypeError, ValueError):
        return "-"


def _vol(v) -> str:
    try:
        n = float(v)
        # volume 单位为手：≥1e4 手折算万手（÷1e4；此前误除 1e6，2026-12-01 修复）
        return f"{n / 1e4:.2f}万手" if n >= 1e4 else f"{n:.0f}手"
    except (TypeError, ValueError):
        return "-"


def _ma(series: pd.Series, n: int) -> list[float | None]:
    return [None if pd.isna(v) else round(float(v), 2) for v in series.rolling(n).mean()]


def _base_axis(extra: dict | None = None) -> dict:
    axis = {
        "axisLine": {"lineStyle": {"color": "#D0D4D9"}},
        "axisLabel": {"color": AXIS_LABEL, "fontSize": 11},
        "splitLine": {"lineStyle": {"color": "#ECEDEF"}},
    }
    if extra:
        axis.update(extra)
    return axis


def _tooltip() -> dict:
    return {
        "trigger": "axis",
        "axisPointer": {"type": "cross", "label": {"backgroundColor": "#EEF0F2"}},
        "backgroundColor": "#FFFFFF",
        "borderColor": GRID,
        "textStyle": {"color": TEXT, "fontSize": 12},
    }


def kline_option(df: pd.DataFrame) -> dict:
    """日/周/月 K 线：蜡烛图 + MA5/10/20 + 成交量（THS 配色：红涨绿跌）。"""
    if df.empty:
        return {}
    dates = df["date"].tolist()
    kdata = df[["open", "close", "low", "high"]].values.tolist()
    ma5, ma10, ma20 = _ma(df["close"], 5), _ma(df["close"], 10), _ma(df["close"], 20)
    vols = df.get("volume", pd.Series([0] * len(df))).tolist() if "volume" in df else [0] * len(df)
    vol_colors = [
        {"value": v, "itemStyle": {"color": UP if c >= o else DOWN}}
        for v, c, o in zip(vols, df["close"], df["open"])
    ]
    return {
        "backgroundColor": "transparent",
        "animation": False,
        "tooltip": _tooltip(),
        "legend": {
            "data": ["MA5", "MA10", "MA20"],
            "textStyle": {"color": AXIS_LABEL},
            "top": 0,
        },
        "grid": [
            {"left": 60, "right": 20, "top": 28, "height": "58%"},
            {"left": 60, "right": 20, "top": "76%", "height": "16%"},
        ],
        "xAxis": [
            {"type": "category", "data": dates, "gridIndex": 0, **_base_axis({"boundaryGap": True})},
            {"type": "category", "data": dates, "gridIndex": 1, **_base_axis({"axisLabel": {"show": False}})},
        ],
        "yAxis": [
            {"type": "value", "scale": True, "gridIndex": 0, **_base_axis()},
            {"type": "value", "gridIndex": 1, **_base_axis({"axisLabel": {"show": False}, "splitLine": {"show": False}})},
        ],
        "dataZoom": [
            {"type": "inside", "xAxisIndex": [0, 1], "start": 60, "end": 100},
            {"type": "slider", "xAxisIndex": [0, 1], "start": 60, "end": 100,
             "bottom": 2, "height": 16, "borderColor": GRID, "fillerColor": "rgba(230,69,69,0.15)",
             "handleStyle": {"color": "#E64545"}, "textStyle": {"color": AXIS_LABEL}},
        ],
        "series": [
            {
                "name": "K线",
                "type": "candlestick",
                "data": kdata,
                "xAxisIndex": 0,
                "yAxisIndex": 0,
                "itemStyle": {"color": UP, "color0": DOWN, "borderColor": UP, "borderColor0": DOWN},
            },
            {"name": "MA5", "type": "line", "data": ma5, "showSymbol": False, "lineStyle": {"width": 1, "color": "#D48806"}},
            {"name": "MA10", "type": "line", "data": ma10, "showSymbol": False, "lineStyle": {"width": 1, "color": "#2563EB"}},
            {"name": "MA20", "type": "line", "data": ma20, "showSymbol": False, "lineStyle": {"width": 1, "color": "#7C3AED"}},
            {"name": "成交量", "type": "bar", "data": vol_colors, "xAxisIndex": 1, "yAxisIndex": 1},
        ],
    }


def minute_option(minute: list[dict]) -> dict:
    """当日分时：价格线 + 均价线（THS：白价黄均）+ 量柱。"""
    if not minute:
        return {}
    times = [str(m.get("time", "")) for m in minute]
    times = [f"{t[:2]}:{t[2:]}" if len(t) == 4 else t for t in times]
    prices = [m.get("price") for m in minute]
    avgs = [m.get("avg_price") for m in minute]
    vols = [m.get("volume") or 0 for m in minute]
    vol_colors = [
        {"value": v, "itemStyle": {"color": UP if (i > 0 and prices[i] >= prices[i - 1]) else DOWN}}
        for i, v in enumerate(vols)
    ]
    return {
        "backgroundColor": "transparent",
        "animation": False,
        "tooltip": _tooltip(),
        "legend": {"data": ["价格", "均价"], "textStyle": {"color": AXIS_LABEL}, "top": 0},
        "grid": [
            {"left": 60, "right": 20, "top": 28, "height": "58%"},
            {"left": 60, "right": 20, "top": "76%", "height": "16%"},
        ],
        "xAxis": [
            {"type": "category", "data": times, "gridIndex": 0, **_base_axis({"boundaryGap": False})},
            {"type": "category", "data": times, "gridIndex": 1, **_base_axis({"axisLabel": {"show": False}})},
        ],
        "yAxis": [
            {"type": "value", "scale": True, "gridIndex": 0, **_base_axis()},
            {"type": "value", "gridIndex": 1, **_base_axis({"axisLabel": {"show": False}, "splitLine": {"show": False}})},
        ],
        "series": [
            {"name": "价格", "type": "line", "data": prices, "showSymbol": False,
             "lineStyle": {"width": 1.4, "color": TEXT}, "color": TEXT},
            {"name": "均价", "type": "line", "data": avgs, "showSymbol": False,
             "lineStyle": {"width": 1.2, "color": AVG_LINE}, "color": AVG_LINE},
            {"name": "成交量", "type": "bar", "data": vol_colors, "xAxisIndex": 1, "yAxisIndex": 1},
        ],
    }


def predict_option(hist: pd.DataFrame, pred: list[dict]) -> dict:
    """预测图：历史收盘（实线）+ LSTM 未来 30 天（红色虚线）。"""
    hist_dates = hist["date"].tolist()[-90:] if not hist.empty else []
    hist_close = hist["close"].tolist()[-90:] if not hist.empty else []
    pred_dates = [p["date"] for p in pred]
    pred_prices = [round(float(p["price"]), 2) for p in pred]
    # 首个预测点接到最后历史点，曲线连续
    if hist_dates:
        pred_dates = [hist_dates[-1]] + pred_dates
        pred_prices = [hist_close[-1]] + pred_prices
    return {
        "backgroundColor": "transparent",
        "animation": False,
        "tooltip": _tooltip(),
        "legend": {"data": ["历史收盘", "LSTM 预测"], "textStyle": {"color": AXIS_LABEL}, "top": 0},
        "grid": {"left": 60, "right": 20, "top": 32, "bottom": 40},
        "xAxis": {"type": "category", "data": hist_dates + pred_dates, **_base_axis({"boundaryGap": False})},
        "yAxis": {"type": "value", "scale": True, **_base_axis()},
        "series": [
            {"name": "历史收盘", "type": "line", "data": hist_close, "showSymbol": False,
             "lineStyle": {"width": 1.4, "color": TEXT}, "color": TEXT},
            {"name": "LSTM 预测", "type": "line", "data": [None] * len(hist_close) + pred_prices,
             "showSymbol": False, "connectNulls": False,
             "lineStyle": {"width": 1.6, "color": "#E64545", "type": "dashed"}, "color": "#E64545"},
        ],
    }


def index_metrics() -> None:
    """三大指数横排（上证/深证成指/创业板指），5 秒自刷新。"""
    cols = st.columns(3)
    specs = [("sh", "000001", "上证指数"), ("sz", "399001", "深证成指"), ("sz", "399006", "创业板指")]
    for col, (mkt, code, name) in zip(cols, specs):
        with col:
            q = api_get_quote_cached(mkt, code)
            if not q:
                st.caption(f"{name} 暂无数据")
                continue
            chg = float(q.get("change") or 0)
            pct = float(q.get("changePercent") or 0)
            st.metric(
                name,
                _f(q.get("price")),
                delta=f"{fmt_signed(chg)}  {fmt_signed(pct, '{:+.2f}%')}",
                delta_color="inverse",  # 涨红跌绿（反色：正=红）
            )


def api_get_quote_cached(market: str, code: str) -> dict | None:
    """绕过 api.py 依赖的轻量引用（避免循环导入）。"""
    from api import get_quote

    return get_quote(market, code)


# ====================================================================

# 基金相关组件
# ===========================================================================

def fund_nav_option(nav_data: list[dict], name: str = "") -> dict:
    """基金单位净值走势：净值线 + 日增长率柱（双 Y 轴）。"""
    if not nav_data:
        return {}
    dates = [d.get("date", "") for d in nav_data]
    navs = [d.get("nav") for d in nav_data]
    pcts = [
        {"value": d.get("dayPct"),
         "itemStyle": {"color": UP if (d.get("dayPct") or 0) >= 0 else DOWN}}
        for d in nav_data
    ]
    return {
        "backgroundColor": "transparent",
        "animation": False,
        "tooltip": _tooltip(),
        "legend": {"data": ["单位净值", "日增长率"], "textStyle": {"color": AXIS_LABEL}, "top": 0},
        "grid": [
            {"left": 62, "right": 62, "top": 30, "height": "60%"},
            {"left": 62, "right": 62, "top": "80%", "height": "14%"},
        ],
        "xAxis": [
            {"type": "category", "data": dates, "gridIndex": 0, **_base_axis({"boundaryGap": False})},
            {"type": "category", "data": dates, "gridIndex": 1,
             **_base_axis({"axisLabel": {"show": False}})},
        ],
        "yAxis": [
            {"type": "value", "scale": True, "gridIndex": 0, "name": "净值",
             "nameTextStyle": {"color": AXIS_LABEL}, **_base_axis()},
            {"type": "value", "gridIndex": 1, "name": "涨跌%",
             "nameTextStyle": {"color": AXIS_LABEL},
             **_base_axis({"axisLabel": {"show": False}, "splitLine": {"show": False}})},
        ],
        "series": [
            {"name": "单位净值", "type": "line", "data": navs, "showSymbol": False,
             "lineStyle": {"width": 1.6, "color": "#F0B90B"}, "color": "#F0B90B",
             "areaStyle": {"color": "rgba(240,185,11,0.10)"}},
            {"name": "日增长率", "type": "bar", "data": pcts, "xAxisIndex": 1, "yAxisIndex": 1},
        ],
    }


def fund_metric_row(items: list[dict], title: str, subtitle: str = "") -> None:
    """精选基金指标行：横向卡片（名称/代码/当日或区间收益/净值/年化）。"""
    if not items:
        st.caption(f"{title} 暂无数据")
        return
    for it in items:
        with st.container(border=True):
            left, mid, right = st.columns([2.4, 1.6, 1.4])
            with left:
                st.markdown(
                    f"**{it.get('name', '')}**　"
                    f"<span style='color:{AXIS_LABEL};font-size:12px'>{it.get('code', '')}</span>",
                    unsafe_allow_html=True,
                )
                tags = it.get("tags") or []
                if tags:
                    tag_html = " ".join(
                        f"<span style='background:rgba(230,69,69,0.12);color:#C62F35;"
                        f"font-size:11px;padding:1px 6px;border-radius:8px'>{t}</span>"
                        for t in tags
                    )
                    st.markdown(tag_html, unsafe_allow_html=True)
            with mid:
                dp = it.get("dayPct")
                wp = it.get("weekPct")
                c1 = up_down_color(dp if dp is not None else 0)
                st.markdown(
                    f"<span style='color:{c1};font-size:20px;font-weight:700'>"
                    f"{fmt_signed(dp, '{:+.2f}%')}</span>"
                    f"<span style='color:{AXIS_LABEL};font-size:11px'>　当日</span>",
                    unsafe_allow_html=True,
                )
                st.markdown(
                    f"<span style='color:{up_down_color(wp if wp is not None else 0)};font-size:12px'>"
                    f"近1周 {fmt_signed(wp, '{:+.2f}%')}</span>",
                    unsafe_allow_html=True,
                )
            with right:
                st.markdown(
                    f"<span style='color:{AXIS_LABEL};font-size:11px'>净值</span> "
                    f"<span style='color:{TEXT}'>{_f(it.get('nav'))}</span><br>"
                    f"<span style='color:{AXIS_LABEL};font-size:11px'>近1年</span> "
                    f"<span style='color:{up_down_color(it.get('yearPct') or 0)}'>"
                    f"{fmt_signed(it.get('yearPct'), '{:+.2f}%')}</span>",
                    unsafe_allow_html=True,
                )


def stock_pick_row(items: list[dict], title: str, period_key: str = "changePct") -> None:
    """精选个股指标行：名称/代码/现价/当日涨幅/区间涨幅/成交额。"""
    if not items:
        st.caption(f"{title} 暂无数据")
        return
    for it in items:
        with st.container(border=True):
            left, mid, right = st.columns([2.4, 1.6, 1.4])
            with left:
                st.markdown(
                    f"**{it.get('name', '')}**　"
                    f"<span style='color:{AXIS_LABEL};font-size:12px'>{it.get('symbol', '')}</span>",
                    unsafe_allow_html=True,
                )
            with mid:
                chg = it.get("changePct")
                pv = it.get(period_key)
                st.markdown(
                    f"<span style='color:{up_down_color(chg or 0)};font-size:20px;font-weight:700'>"
                    f"{fmt_signed(chg, '{:+.2f}%')}</span>"
                    f"<span style='color:{AXIS_LABEL};font-size:11px'>　当日</span>",
                    unsafe_allow_html=True,
                )
                if period_key != "changePct" and pv is not None:
                    st.markdown(
                        f"<span style='color:{up_down_color(pv)};font-size:12px'>"
                        f"近5日 {fmt_signed(pv, '{:+.2f}%')}</span>",
                        unsafe_allow_html=True,
                    )
            with right:
                amt = it.get("amount")
                amt_txt = f"{amt / 1e8:.2f}亿" if isinstance(amt, (int, float)) else "-"
                st.markdown(
                    f"<span style='color:{AXIS_LABEL};font-size:11px'>现价</span> "
                    f"<span style='color:{TEXT}'>{_f(it.get('price'))}</span><br>"
                    f"<span style='color:{AXIS_LABEL};font-size:11px'>成交额</span> "
                    f"<span style='color:{TEXT}'>{amt_txt}</span>",
                    unsafe_allow_html=True,
                )
# ====================== Agent 管家团队可视化（管家命名 + 运行状态推导） ======================

# agent 英文名 -> (卡片名, 图标, 一句话职能)；
# 命名参考腾讯 Marvis「职能+管家」四字风格，职能与装配 yml 的专家分工一一对应
AGENT_CARDS: dict[str, tuple[str, str, str]] = {
    "InvestmentAdvisorSupervisor": ("队长", "👑", "拆解问题、分派专家、汇总结论"),
    "MarketAnalysisAgent": ("行情管家", "🌐", "宏观·行业·基本面与消息面"),
    "QuantTechnicalAgent": ("技术管家", "📈", "量价趋势·支撑阻力·波动分析"),
    "PersonalTradeProfileAgent": ("持仓管家", "💼", "我的持仓与交易画像"),
    "RiskAssessmentAgent": ("风控管家", "🛡️", "风险识别与仓位风控边界"),
    "PortfolioAdviceAgent": ("组合管家", "🧩", "配置建议·仓位纪律·观察清单"),
    "ComplianceDisclosureAgent": ("合规管家", "⚖️", "合规审查与免责声明"),
    # ---- 立项扩展专家（申报书 8 类垂直投研 Agent 补齐）----
    "SentimentAnalysisAgent": ("舆情管家", "📰", "新闻舆情·舆论倾向·市场情绪面"),
    "EventAnalysisAgent": ("事件管家", "⚡", "新闻事件识别·利好利空·影响时效"),
    "CapitalFlowAgent": ("资金管家", "💰", "主力资金·大中小单·资金面强弱"),
}


def agent_card_name(agent_name: str) -> str:
    """agent 英文名 -> 管家卡片名（未登记的 agent 原样返回）。"""
    return AGENT_CARDS.get(agent_name, (agent_name, "🤖", ""))[0]


def agent_card(agent_id: str) -> tuple[str, str, str]:
    """agentId 或英文名 -> (卡片名, 图标, 职能)；investment-advisor 映射为「队长」。"""
    if agent_id == "investment-advisor":
        agent_id = "InvestmentAdvisorSupervisor"
    return AGENT_CARDS.get(agent_id, (agent_id, "🤖", ""))


# ====================== Agent 思考芯片流（ZCode 式：实时流出 / 回放共用） ======================

# 技能加载工具名（8091 装配 yml 的 tool-skills-list → load_skill）：
# 它和其他工具走同一条 tool 轨迹事件，展示时单列为「技能」
SKILL_TOOL = "load_skill"


def _step_offset(e: dict, base_ts: float | None) -> tuple[str, str]:
    """步骤相对 base_ts 的开始时刻：返回 (HTML 片段, 纯文本)；base_ts 为空时均为空串。"""
    ts = e.get("ts")
    if base_ts is None or ts is None:
        return "", ""
    dur = e.get("durationMs")
    # llm_call / tool 的 ts 是结束时刻，回拨出开始时刻
    began = float(ts) - (float(dur) / 1000 if isinstance(dur, (int, float)) else 0.0)
    offset = f"+{max(began - base_ts, 0.0):.1f}s"
    return (
        f"<span style='color:#9CA3AF;font-size:11px;font-variant-numeric:tabular-nums'>{offset}</span> ",
        f"{offset} ",
    )


def _step_searchable(e: dict) -> str:
    """步骤的可检索文本：类型 + 管家名 + 工具/技能/专家名 + 入参 + 结果（轨迹搜索用）。"""
    parts = [
        str(e.get("type") or ""), str(e.get("agent") or ""),
        agent_card(str(e.get("agent") or ""))[0], str(e.get("name") or ""),
        agent_card(str(e.get("name") or ""))[0],
        json.dumps(e.get("args") or {}, ensure_ascii=False) if e.get("args") else "",
        str(e.get("result") or ""), str(e.get("narration") or ""),
    ]
    return " ".join(parts).lower()


def _clip(text: str, limit: int) -> str:
    """单行展示用的文本截断。"""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


def render_thinking_chips(events: list[dict], base_ts: float | None = None, query: str = "") -> None:
    """把轨迹事件渲染为纵向决策芯片：🧠决策 / 💭思考(推理模型才有) / 🔧工具·📘技能(可展开看入参结果) / ➡️转交 / 📤输出。

    run_start 不渲染；生成中与完成后的回放使用同一渲染，保证视觉一致。
    进行中的模型/工具调用（agent_events 折算出的 _open 事件）显示为「思考中…」/「执行中…」。
    base_ts：给定时每步前缀显示相对该时刻的开始耗时（轨迹页签的调用明细用）；
    query：非空时只渲染能匹配该关键字的步骤。
    """
    needle = query.strip().lower()
    for e in events:
        etype = e.get("type")
        if etype == "run_start":
            continue
        if needle and needle not in _step_searchable(e):
            continue
        offset_html, offset_text = _step_offset(e, base_ts)
        dur = f" · {e.get('durationMs')}ms" if e.get("durationMs") is not None else ""
        who = agent_card(str(e.get("agent") or ""))[0]
        if etype == "llm_call":
            st.markdown(
                f"{offset_html}<span style='color:#2563EB;font-size:12px'>🧠 {html_lib.escape(who)} 决策{dur} · "
                f"{html_lib.escape(str(e.get('result') or ''))}</span>",
                unsafe_allow_html=True,
            )
            reasoning = str(e.get("reasoning") or "").strip()
            narration = str(e.get("narration") or "").strip()
            if narration:
                # 模型先说后做：调工具前说的那句话（生成时先在回答区流出，随后移到这里）
                st.markdown(
                    f"<span style='color:#57606A;font-size:12px'>💬 {html_lib.escape(_clip(narration, 200))}</span>",
                    unsafe_allow_html=True,
                )
            if reasoning:
                # 推理模型的思考文本：只在生成过程实时可见（8091 的 trace 不落库）
                with st.expander("💭 思考过程", expanded=bool(e.get("_open"))):
                    st.markdown(
                        "<div style='color:#57606A;font-size:12px;line-height:1.7;white-space:pre-wrap'>"
                        f"{html_lib.escape(reasoning)}</div>",
                        unsafe_allow_html=True,
                    )
        elif etype == "transfer":
            target = agent_card(str(e.get("name") or ""))[0]
            st.markdown(
                f"{offset_html}<span style='color:#D97706;font-size:12px'>➡️ 转交 {html_lib.escape(target)}</span>",
                unsafe_allow_html=True,
            )
        elif etype == "tool":
            args_text = json.dumps(e.get("args") or {}, ensure_ascii=False)
            result_text = str(e.get("result") or "")
            is_skill = e.get("name") == SKILL_TOOL
            if is_skill:
                shown = "📘 技能 " + str((e.get("args") or {}).get("skill_name") or "")
            else:
                shown = "🔧 " + str(e.get("name") or "")
            with st.expander(f"{offset_text}{shown} · {who}{dur}", expanded=False):
                st.markdown(
                    f"<div style='color:#57606A;font-size:11px;line-height:1.7'>入参　"
                    f"<code style='color:#6B7280;word-break:break-all'>{html_lib.escape(args_text)}</code><br>"
                    f"结果　{html_lib.escape(result_text[:300])}</div>",
                    unsafe_allow_html=True,
                )
        elif etype == "agent_text":
            st.markdown(
                f"{offset_html}<span style='color:#00A67D;font-size:12px'>📤 {html_lib.escape(who)} 输出结论</span>",
                unsafe_allow_html=True,
            )


def agent_thinking_stream(events: list[dict], live: bool = False) -> None:
    """思考过程折叠块：live=生成中（默认展开 + 尾部进行中提示），否则收起态回放。"""
    steps = [e for e in events if e.get("type") != "run_start"]
    if live:
        with st.expander(f"深度思考中… · 已 {len(steps)} 步", expanded=True):
            render_thinking_chips(events)
            st.markdown(
                "<span style='color:#D97706;font-size:12px'>● 思考继续中…</span>",
                unsafe_allow_html=True,
            )
    else:
        with st.expander(f"已深度思考 · {len(steps)} 步", expanded=False):
            render_thinking_chips(events)


def slice_current_run(events: list[dict]) -> list[dict]:
    """切出最后一个 run_start 之后的轨迹片段（即最近一次提问的执行过程）。"""
    last = -1
    for i, e in enumerate(events):
        if e.get("type") == "run_start":
            last = i
    return events[last:] if last >= 0 else list(events)


def agent_team_status(events: list[dict], running: bool) -> dict[str, str]:
    """由轨迹片段推导各 agent 状态。

    有事件的 agent = done；对话仍在进行时，最后一条事件的 agent = running（正在打点者）。
    """
    status: dict[str, str] = {}
    for e in events:
        if e.get("type") != "run_start" and e.get("agent"):
            status[e["agent"]] = "done"
    if running and events:
        last_agent = events[-1].get("agent")
        if last_agent:
            status[last_agent] = "running"
    return status


# ====================== Agent 轨迹时间线（DeepSeek 式「轨迹」页签：泳道图 + 统计 + 明细） ======================

# 泳道自上而下：输入（提问标记）/ 模型 / 技能 / 工具 / 专家（子调用的时间跨度）
TRAJECTORY_LANES: tuple[tuple[str, str], ...] = (
    ("input", "输入"), ("model", "模型"), ("skill", "技能"), ("tool", "工具"), ("expert", "专家"),
)
# 泳道配色：紫=模型、绿=技能、橙=工具、蓝=专家（对齐 DeepSeek 轨迹图）
LANE_COLOR: dict[str, str] = {
    "input": "#6B7280", "model": "#7C3AED", "skill": "#059669", "tool": "#EA580C", "expert": "#2563EB",
}

# 时间轴刻度候选（秒）：取使刻度数不超过 8 的最小档
_AXIS_STEPS = (0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600)

_TRAJECTORY_CSS = """
.lghj-traj{font-size:12px;color:#1F2328}
.lghj-traj-row{display:flex;align-items:center;height:28px}
.lghj-traj-lbl{flex:0 0 52px;color:#6B7480;font-size:12px}
.lghj-traj-lane{position:relative;flex:1 1 auto;height:18px;background:#F3F4F6;border-radius:4px;overflow:hidden}
.lghj-traj-blk{position:absolute;top:0;height:18px;border-radius:4px;color:#fff;font-size:11px;
  line-height:18px;overflow:hidden;white-space:nowrap;padding:0 5px;box-sizing:border-box;cursor:default}
.lghj-traj-dim{opacity:.15}
.lghj-traj-run{background-image:repeating-linear-gradient(135deg,rgba(255,255,255,0) 0 6px,rgba(255,255,255,.4) 6px 12px);
  animation:lghj-traj-pulse 1.1s ease-in-out infinite}
.lghj-traj-axis{position:relative;height:18px;margin:2px 0 0 52px;color:#6B7480;font-size:10px}
.lghj-traj-axis span{position:absolute;transform:translateX(-50%)}
@keyframes lghj-traj-pulse{0%,100%{opacity:1}50%{opacity:.55}}
"""


def format_duration(duration_ms: int | float | None) -> str:
    """毫秒 → 人读时长（<1min 保留一位小数，≥1min 用分秒）。"""
    if duration_ms is None:
        return "—"
    seconds = duration_ms / 1000
    if seconds < 60:
        return f"{seconds:.1f}s"
    return f"{int(seconds // 60)}m{int(seconds % 60):02d}s"


def trajectory_view(
    events: list[dict], running: bool = False, now: float | None = None
) -> dict:
    """把一段轨迹折算成时间线模型（纯计算，供泳道图 / 统计 / 明细共用）。

    入参是 trace 形状的事件列表：/api/v1/trace 的片段（回放），或生成中的实时折算
    （agent_events.reduce_events，含 _open 的进行中调用）。返回：
        start / end   起止时间戳（秒；生成中 end 取当前时刻）
        root          队长（run_start 的 agent）
        blocks        时间块 [{lane, kind, start, end, agent, name, args, result, durationMs, running}]
        events        入参原样（明细列表用）
        stats         {durationMs, rounds, calls, subCalls}
                      轮次 = 队长的模型决策次数；调用 = 技能与工具次数（全体管家）；
                      子调用 = 队长转交专家的次数
    """
    now = time.time() if now is None else now
    blocks: list[dict] = []
    open_llm: dict[str, dict] = {}                       # agent -> 进行中的模型块
    open_tool: dict[tuple[str, str], dict] = {}          # (agent, name) -> 进行中的技能/工具块
    open_expert: dict[str, dict] = {}                    # 专家名 -> 进行中的专家块
    start: float | None = None
    last_ts = 0.0                                      # 最后一个事件的发生时刻（本轮的收尾）
    root = ""
    rounds = calls = sub_calls = 0

    for e in events:
        etype = e.get("type") or ""
        agent = str(e.get("agent") or "")
        ts = float(e.get("ts") or 0.0)
        last_ts = max(last_ts, ts)
        dur_ms = e.get("durationMs")
        # llm_call / tool 的 ts 是结束时刻，回拨出开始时刻
        at = ts - float(dur_ms) / 1000 if isinstance(dur_ms, (int, float)) else ts

        # 专家块在执行权回到其他管家手上时收口
        for name in [n for n in open_expert if n != agent]:
            open_expert.pop(name).update(end=at, running=False)

        if etype == "run_start":
            start, root = ts, agent
            blocks.append({"lane": "input", "kind": "input", "start": ts, "end": ts, "agent": agent,
                           "name": str(e.get("name") or ""), "args": None, "result": "",
                           "durationMs": 0, "running": False})
        elif etype == "llm_call":
            if agent == root:
                rounds += 1
            block = open_llm.pop(agent, None)
            if block is None:
                block = {"lane": "model", "kind": "model", "start": at, "agent": agent, "name": ""}
                blocks.append(block)
            in_progress = bool(e.get("_open"))
            block.update(end=None if in_progress else ts, result=str(e.get("result") or ""),
                         durationMs=dur_ms, running=in_progress, narration=e.get("narration"))
        elif etype == "tool":
            is_skill = e.get("name") == SKILL_TOOL
            calls += 1
            kind = "skill" if is_skill else "tool"
            key = (agent, str(e.get("name") or ""))
            block = open_tool.pop(key, None)
            if block is None:
                block = {"lane": kind, "kind": kind, "start": at, "agent": agent, "name": key[1]}
                blocks.append(block)
            in_progress = bool(e.get("_open"))
            block.update(end=None if in_progress else ts, args=e.get("args"),
                         result=str(e.get("result") or ""), durationMs=dur_ms, running=in_progress)
        elif etype == "transfer":
            sub_calls += 1
            block = {"lane": "expert", "kind": "expert", "start": ts, "end": None, "agent": agent,
                     "name": str(e.get("name") or ""), "args": None, "result": "",
                     "durationMs": None, "running": True}
            open_expert[block["name"]] = block
            blocks.append(block)
        elif etype == "agent_text":
            block = open_expert.pop(agent, None)  # 专家给出结论 → 本次子调用结束
            if block is not None:
                block.update(end=ts, running=False)

    if start is None:
        start = min((b["start"] for b in blocks), default=now)
    # 未收尾的块：生成中延伸到「现在」；回放时收拢为零长（残存的进行中占位）
    ends = [last_ts] + [
        b["end"] if b["end"] is not None else (now if running else b["start"]) for b in blocks
    ]
    if running:
        ends.append(now)
    end = max(max(ends), start)
    for b in blocks:
        if b["end"] is None:
            b["end"] = now if running else b["start"]
    return {
        "start": start,
        "end": end,
        "root": root,
        "blocks": blocks,
        "events": list(events),
        "stats": {
            "durationMs": int((end - start) * 1000),
            "rounds": rounds,
            "calls": calls,
            "subCalls": sub_calls,
        },
    }


def _block_searchable(b: dict) -> str:
    """时间块的可检索文本：管家名 + 技能/工具/专家名 + 入参 + 结果（轨迹搜索用）。"""
    args = b.get("args")
    return " ".join([
        agent_card(str(b.get("agent") or ""))[0],
        str(b.get("name") or ""), agent_card(str(b.get("name") or ""))[0],
        json.dumps(args, ensure_ascii=False) if args else "",
        str(b.get("result") or ""), str(b.get("narration") or ""),
    ]).lower()


def trajectory_html(view: dict, query: str = "") -> str:
    """泳道时间线 HTML（输入/模型/技能/工具/专家 + 时间轴）：每个时间块一条色带，悬停看详情。

    query 非空时不匹配的块变淡；进行中的块带斜纹并闪烁（随页面刷新片段向右生长）。
    """
    start, end = view["start"], view["end"]
    span = max(end - start, 1e-3)
    needle = query.strip().lower()

    def _pos(t: float) -> float:
        return (t - start) / span * 100

    rows = []
    for lane, label in TRAJECTORY_LANES:
        cells = []
        for b in view["blocks"]:
            if b["lane"] != lane:
                continue
            meta, icon = agent_card(str(b.get("agent") or ""))[:2]
            dur = f" · {b['durationMs']}ms" if b.get("durationMs") is not None else ""
            if b["kind"] == "input":
                cells.append(
                    '<span class="lghj-traj-blk" style="left:0;width:auto;padding:0 7px;'
                    f'background:{LANE_COLOR["input"]}" title="{html_lib.escape(str(b.get("name") or "提问"))}">'
                    "● 提问</span>"
                )
                continue
            if b["kind"] == "expert":
                who, icon = agent_card(str(b.get("name") or ""))[:2]
                title = f"子调用：{who}（{meta} 转交）"
            else:
                who = meta
                if b["kind"] == "skill":
                    skill = str(((b.get("args") or {}).get("skill_name")) or "")
                    title = f"{meta} 加载技能：{skill}{dur}"
                elif b["kind"] == "tool":
                    title = f"{meta} 调用工具：{b.get('name')}{dur}"
                else:
                    title = f"{meta} 模型决策{dur} · {b.get('result') or ''}"
            left = _pos(b["start"])
            width = max(_pos(b["end"]) - left, 0.0)
            # 宽度足够才写名字，很窄只留图标，再窄留空（详情看悬停提示）
            text = f"{icon}{who}" if width >= 11 else (icon if width >= 2.5 else "")
            classes = "lghj-traj-blk"
            if b.get("running"):
                classes += " lghj-traj-run"
            if needle and needle not in _block_searchable(b):
                classes += " lghj-traj-dim"
            cells.append(
                f'<span class="{classes}" style="left:{left:.2f}%;width:{max(width, 0.4):.2f}%;'
                f'background:{LANE_COLOR[lane]}" title="{html_lib.escape(title)}">'
                f"{html_lib.escape(text)}</span>"
            )
        rows.append(
            f'<div class="lghj-traj-row"><span class="lghj-traj-lbl">{label}</span>'
            f'<div class="lghj-traj-lane">{"".join(cells)}</div></div>'
        )

    step = next((s for s in _AXIS_STEPS if span / s <= 8), _AXIS_STEPS[-1])
    if span / step > 8:  # 超长轨迹：按 10 分钟向上取整，保证刻度数有界
        step = math.ceil(span / 8 / 600) * 600
    ticks, t = [], 0.0
    while t <= span + 1e-9:
        ticks.append(t)
        t += step
    axis = "".join(
        f'<span style="left:{_pos(start + tick):.2f}%">{format_duration(tick * 1000)}</span>'
        for tick in ticks
    )
    return (
        f"<style>{_TRAJECTORY_CSS}</style>"
        '<div class="lghj-traj">'
        + "".join(rows)
        + f'<div class="lghj-traj-axis">{axis}</div>'
        "</div>"
    )


def render_trajectory(view: dict, query: str = "") -> None:
    """渲染泳道时间线 + 调用明细（统计条与搜索框由调用方绘制，搜索框需要 widget key）。

    明细复用 render_thinking_chips（带相对耗时），query 非空时只留匹配的步骤。
    """
    st.html(trajectory_html(view, query))
    st.markdown("**调用明细**")
    render_thinking_chips(view["events"], base_ts=view["start"], query=query)
