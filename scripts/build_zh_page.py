"""Build docs/zh/index.html (Chinese page) from docs/index.html by replacing the English text.

    python scripts/build_zh_page.py

Every replacement must match exactly, so if the English page changes, this script fails loudly
instead of producing a half-translated page. Update the pairs below to match.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EN = ROOT / "docs/index.html"
ZH = ROOT / "docs/zh/index.html"

HTML = [
    ('<html lang="en">', '<html lang="zh-CN">'),
    ("<title>datagate: each agent sees only its client's share of the data</title>",
     "<title>datagate：每个 agent 只能看到它所属客户被授权的数据</title>"),
    ('''content="An open-source MCP server that gives each client's AI agent only the datasets, columns and rows it is entitled to, plus evidence of how far to trust them."''',
     '''content="开源 MCP 服务器：每个客户的 AI agent 只能访问被授权的数据集、列和行，并附带数据可信度证据。"'''),
    ('url("fonts/', 'url("../fonts/'),
    ('--display: "Archivo Black", "Arial Black", system-ui, sans-serif;',
     '--display: "Archivo Black", "PingFang SC", "Noto Sans CJK SC", "Noto Sans SC", "Microsoft YaHei", system-ui, sans-serif;'),
    ('--text: "DM Sans", system-ui, -apple-system, "Segoe UI", sans-serif;',
     '--text: "DM Sans", "PingFang SC", "Noto Sans CJK SC", "Noto Sans SC", "Microsoft YaHei", system-ui, sans-serif;'),
    ('<a class="skip" href="#main">Skip to content</a>', '<a class="skip" href="#main">跳到正文</a>'),
    ('<a class="nav opt" href="#agent">Try the agent</a>', '<a class="nav opt" href="#agent">试用 agent</a>'),
    ('<a class="nav opt" href="#how">How it works</a>', '<a class="nav opt" href="#how">工作原理</a>'),
    ('<a class="nav" href="zh/" lang="zh-CN" hreflang="zh-CN">中文</a>', '<a class="nav" href="../" lang="en" hreflang="en">EN</a>'),
    ("<h1>Each agent sees only its client's share.</h1>", "<h1>每个 agent，只看到它该看的数据。</h1>"),
    ('''<p class="lede">datagate is an open-source MCP server for data teams. Clients' AI agents read your data directly,
      but only the datasets, columns and rows that client is entitled to, along with proof of how fresh and clean it is.</p>''',
     '''<p class="lede">datagate 是面向数据团队的开源 MCP 服务器。客户的 AI agent 可以直接读取你的数据，
      但只能访问该客户被授权的数据集、列和行，并同时拿到数据新鲜度和质量的证据。</p>'''),
    ('''<p id="gate-title">One dataset, <strong id="ds-name">pond_conditions</strong>, as each client's agent sees it</p>''',
     '''<p id="gate-title">同一个数据集 <strong id="ds-name">pond_conditions</strong>，在不同客户的 agent 眼中</p>'''),
    ('aria-label="Choose a client"', 'aria-label="选择客户"'),
    ('''<span><i class="g"></i>delivered to this client's agent</span><span><i class="b"></i>withheld by datagate (shown here so you can see what's hidden)</span>''',
     '''<span><i class="g"></i>交付给该客户的 agent</span><span><i class="b"></i>被 datagate 屏蔽（此处显示出来，方便你看到哪些被隐藏）</span>'''),
    ('''<a class="btn primary" href="#agent">Ask this client's agent</a>''', '''<a class="btn primary" href="#agent">向该客户的 agent 提问</a>'''),
    ('''<a class="btn" href="https://github.com/yang00333/datagate">Read the code</a>''', '''<a class="btn" href="https://github.com/yang00333/datagate">查看代码</a>'''),
    ("<h2>Talk to an agent connected to datagate</h2>", "<h2>和接入 datagate 的 agent 对话</h2>"),
    ('<h3 id="chat-title">Ask a question</h3>', '<h3 id="chat-title">提个问题</h3>'),
    ('''<p class="hint">Real model, real tools, real pipeline output. Try asking for something this client can't see.</p>''',
     '''<p class="hint">真实模型、真实工具、真实管道产出的数据。试着问一些这个客户无权查看的内容。</p>'''),
    ('<label class="skip" for="ask">Your question</label>', '<label class="skip" for="ask">你的问题</label>'),
    ('''placeholder="Ask about this client's data"''', '''placeholder="就该客户的数据提问"'''),
    ('<button type="submit" id="ask-btn">Ask</button>', '<button type="submit" id="ask-btn">提问</button>'),
    ("<h3>What datagate did</h3>", "<h3>datagate 做了什么</h3>"),
    ('''<p class="hint">Every tool call the agent made for the last answer, and what datagate sent back.</p>''',
     '''<p class="hint">agent 为上一个回答调用的每个工具，以及 datagate 返回的结果。</p>'''),
    ('''<div id="trace"><p class="trace-empty">Ask a question to see the agent's tool calls here.</p></div>''',
     '''<div id="trace"><p class="trace-empty">提问后，这里会显示 agent 的工具调用。</p></div>'''),
    ("<summary>Call the tools yourself</summary>", "<summary>自己调用这些工具</summary>"),
    ("<h2>From pipeline to agent, with the gate in between</h2>", "<h2>从数据管道到 agent，中间隔着一道门</h2>"),
    ('''<p class="sub">Connecting an agent to a database is easy. Making sure a supplier's agent can't read your internal capacity numbers,
        and that every agent knows when the data was last validated, is the part datagate handles.</p>''',
     '''<p class="sub">把 agent 连到数据库很容易。难的是确保供应商的 agent 读不到你内部的产能数据，
        并让每个 agent 都知道数据上次校验是什么时候。datagate 负责的就是这部分。</p>'''),
    ('''<li><h3>Prepare</h3><p>A pipeline cleans and checks the data and writes a run report. The demo uses
          <a href="https://yang00333.github.io/data-to-ai-foundations">Data-to-AI Foundations</a> runs for a fish farm and a semiconductor test floor.</p></li>''',
     '''<li><h3>准备</h3><p>数据管道清洗、校验数据并生成运行报告。演示使用
          <a href="https://yang00333.github.io/data-to-ai-foundations">Data-to-AI Foundations</a> 为一家养鱼场和一个半导体测试车间跑出的结果。</p></li>'''),
    ('''<li><h3>Grant</h3><p>One YAML catalog lists the datasets and what each column means, how the business objects link
          (a reading belongs to a pond, a pond to a farm), shared metric definitions, and which columns and rows each client may see.
          Each client gets its own key.</p></li>''',
     '''<li><h3>授权</h3><p>一个 YAML 目录文件列出所有数据集和每列的含义、业务对象之间的关联（读数属于鱼塘，鱼塘属于养殖场）、
          统一的指标定义，以及每个客户可以看到哪些列和行。每个客户拿到自己的密钥。</p></li>'''),
    ('''<li><h3>Serve</h3><p>Any MCP agent (Claude, ChatGPT, Gemini, your own) connects with that key. datagate checks every request
          and builds every query itself.</p></li>''',
     '''<li><h3>服务</h3><p>任何 MCP agent（Claude、ChatGPT、Gemini、通义千问、DeepSeek 或自建 agent）都可以用该密钥接入。
          datagate 检查每个请求，并自己生成每一条查询。</p></li>'''),
    ("<h2>Five tools, nothing more</h2>", "<h2>五个工具，仅此而已</h2>"),
    ('''<p class="sub">Agents never send SQL. They pick from these, and datagate checks each column and row against the client's grants.</p>''',
     '''<p class="sub">agent 从不发送 SQL。它们只能从这五个工具中选择，datagate 会按客户的授权逐列、逐行检查。</p>'''),
    ("<dd>The datasets this client can use, with how often they update.</dd>", "<dd>该客户可以使用的数据集，以及各自的更新频率。</dd>"),
    ("<dd>The client's columns with their meanings, row count and sample rows. Withheld columns are not mentioned.</dd>",
     "<dd>该客户可见的列及其含义、行数和示例行。被屏蔽的列不会被提及。</dd>"),
    ("<dd>The business objects this client can see, how they link, and the metrics defined once for everyone.</dd>",
     "<dd>该客户可见的业务对象、对象之间的关联，以及所有人共用的指标定义。</dd>"),
    ("<dd>When the data was validated, which checks passed, and which rows were held back and why.</dd>",
     "<dd>数据何时校验、哪些检查通过、哪些行被拦下以及原因。</dd>"),
    ("<dd>Filters, totals and trends over granted columns and rows only, up to 100 rows. Group by day, week or month, filter on totals, and use linked columns like <code>product.product_family</code> and shared metrics.</dd>", "<dd>只能对已授权的列和行做筛选、汇总和趋势分析，最多返回 100 行。可以按天、周、月分组，按汇总结果筛选，也可以用 <code>product.product_family</code> 这样的关联列和统一指标。</dd>"),
    ("<h2>Run it on your own data</h2>", "<h2>在你自己的数据上运行</h2>"),
    ('<p class="sub">Python 3.10+, SQLite or DuckDB. The demo catalog and data are in the repository.</p>',
     '<p class="sub">需要 Python 3.10+，支持 SQLite 或 DuckDB。演示用的目录文件和数据都在代码库里。</p>'),
    ('''<p>Add it to Claude Desktop as an MCP server with the same command, then ask
        "Can I trust the test capacity plan? Which days are we short of tester hours?"</p>''',
     '''<p>用同样的命令把它添加为 MCP 服务器。在国内可以用 Cherry Studio 搭配通义千问或 DeepSeek，然后问：
        “测试产能计划可信吗？哪些天测试机时不够？”</p>'''),
    ('''<p>Built by <strong>Yang Chen</strong>, founding engineer of a data-delivery platform that served 30+ PB across 36,000 datasets
      to hundreds of analysts and clients. datagate brings the same idea, one catalog with per-client grants, to AI agents.</p>''',
     '''<p>作者 <strong>Yang Chen</strong>，曾作为 founding engineer 搭建数据交付平台，服务 30PB 以上、36,000 个数据集，
      覆盖数百名分析师和客户。datagate 把同样的思路（一个目录、按客户授权）带给 AI agent。</p>'''),
    ("&nbsp; MIT licensed</p>", "&nbsp; MIT 开源许可</p>"),
    ('import { Gate } from "./gate.js";', 'import { Gate } from "../gate.js";'),
    ('await fetch("demo-data.json")', 'await fetch("../demo-data.json")'),
]

ZH_DATA = '''const CLIENTS = {
  pond_ops:           { label: "养殖场团队",   domain: "养鱼场",       dataset: "pond_conditions",
    who: "养鱼场自己的运营团队",
    ask: ["这些鱼塘数据可信吗？", "溶解氧什么时候最低？最低是多少？", "总共投喂了多少饲料？"] },
  feed_partner:       { label: "饲料供应商",   domain: "养鱼场",       dataset: "pond_conditions",
    who: "外部的饲料供应商",
    ask: ["总共投喂了多少饲料？", "这个鱼塘属于哪个养殖场？", "溶解氧水平怎么样？"] },
  test_ops:           { label: "测试团队",     domain: "芯片测试车间", dataset: "test_capacity_plan",
    who: "晶圆厂的测试运营团队",
    ask: ["测试计划数据可信吗？", "PA-100 哪些天测试机时不够？", "哪个产品系列最常出现测试机时不足？"] },
  materials_supplier: { label: "物料供应商",   domain: "芯片测试车间", dataset: "test_capacity_plan",
    who: "外部的物料供应商",
    ask: ["我供应的产品里哪些有缺料风险？", "PC-310 需要多少物料？", "可用的测试机时有多少？"] },
};
const COLS = {
  ts: "时间", pond_id: "鱼塘编号", do_mg_l: "平均溶解氧（mg/L）", do_min_mg_l: "区间内最低溶解氧（mg/L）",
  ph: "水体 pH", water_temp_c: "水温（°C）", air_temp_c: "气温（°C）", rain_mm: "区间降雨量（mm）",
  feed_kg: "区间投喂量（kg）", low_oxygen: "溶解氧低于安全线时为 true",
  product_id: "产品编号", units_on_hand: "库存物料数量", planned_lots: "当天计划测试批次", tester_hours: "可用测试机时",
  test_hours_per_lot: "每批所需测试机时", units_per_lot: "每批消耗物料数", tester_hours_needed: "所需测试机时",
  capacity_gap_hours: "富余机时（负数表示不足）", material_needed_units: "所需物料数量", material_cover_ratio: "库存/需求（低于 1 表示缺料）",
};
const PROBLEMS = {
  busy: "Gemini 当前负载过高（Google 端），请一分钟后再试。",
  rate_limited: "演示已达到 Gemini 的调用频率上限，请一分钟后再试。",
  location: "Gemini 因服务器所在地区拒绝了请求。",
  model_not_found: "配置的 Gemini 模型不存在。",
  bad_key: "Gemini API 密钥无效。",
  model_error: "Gemini 返回了错误，请稍后再试。",
  timeout: "Gemini 太久没有回应，请稍后再试。",
  deadline: "这个问题耗时太长（Gemini 较慢），请重试或换个简单点的问题。",
};
'''

JS = [
    ('`${granted.length} of ${cols.length} columns delivered`', '`共 ${cols.length} 列，交付 ${granted.length} 列`'),
    ('blocked ? "Withheld: this agent never sees it" : ds.columns[d.dataset.col][1]',
     'blocked ? "已屏蔽：该 agent 永远看不到" : (COLS[d.dataset.col] || ds.columns[d.dataset.col][1])'),
    ('`${d.dataset.col}: ${blocked ? "withheld" : "delivered"}`', '`${d.dataset.col}：${blocked ? "已屏蔽" : "已交付"}`'),
    ("`The agent is working for ${c.who}. It can only reach data through datagate's five tools, with this client's key.`",
     "`这个 agent 为${c.who}工作。它只能用该客户的密钥，通过 datagate 的五个工具访问数据。用中文提问，它会用中文回答。`"),
    ("`Ask as the ${c.label.toLowerCase()}`", "`以${c.label}的身份提问`"),
    ('''$("trace").innerHTML = '<p class="trace-empty">Ask a question to see the agent\\'s tool calls here.</p>';''',
     '''$("trace").innerHTML = '<p class="trace-empty">提问后，这里会显示 agent 的工具调用。</p>';'''),
    ('"The agent answered without calling a tool."', '"agent 没有调用工具就直接回答了。"'),
    ('.error ? "Refused by datagate" : "Answered"', '.error ? "被 datagate 拒绝" : "已返回"'),
    ('"The live agent isn\'t connected. Use “Call the tools yourself” instead."', '"在线 agent 尚未连接，请使用下方的“自己调用这些工具”。"'),
    ('"Calling datagate…"', '"正在调用 datagate……"'),
    ('"No reply from the agent server after 90 seconds. Some networks (for example in mainland China) block it; you can still use \\u201cCall the tools yourself\\u201d below."',
     '"90 秒内没有收到 agent 服务器的回复。部分网络（例如中国大陆）可能无法访问该服务器，你仍然可以使用下方的“自己调用这些工具”。"'),
    ('"Couldn\'t reach the agent server. Some networks (for example in mainland China) block it; you can still use \\u201cCall the tools yourself\\u201d below."',
     '"无法连接 agent 服务器。部分网络（例如中国大陆）可能无法访问该服务器，你仍然可以使用下方的“自己调用这些工具”。"'),
    ('''throw new Error((data.error || "The agent couldn't answer. Try again in a moment.") + (data.detail ? `\\n\\nDetails: ${data.status || ""} ${data.detail}` : "") + (data.meta?.rid ? `\\nLog id: ${data.meta.rid}` : ""));''',
     '''throw new Error((PROBLEMS[data.problem] || data.error || "agent 暂时无法回答，请稍后再试。") + (data.detail ? `\\n\\n详情：${data.status || ""} ${data.detail}` : "") + (data.meta?.rid ? `\\n日志编号：${data.meta.rid}` : ""));'''),
    ('`${data.meta.model} · ${data.meta.steps} step(s)`', '`${data.meta.model} · ${data.meta.steps} 步`'),
    ('` · ${(data.meta.total_ms / 1000).toFixed(1)} s · log ${data.meta.rid}`', '` · ${(data.meta.total_ms / 1000).toFixed(1)} 秒 · 日志 ${data.meta.rid}`'),
    ('e.message || "The agent couldn\'t be reached. Try again in a moment."', 'e.message || "无法连接 agent，请稍后再试。"'),
]


def main() -> None:
    zh = EN.read_text(encoding="utf-8")
    for old, new in HTML:
        if old not in zh:
            raise SystemExit(f"English text not found, update scripts/build_zh_page.py:\n{old[:120]}")
        zh = zh.replace(old, new)
    start, end = zh.index("const CLIENTS = {"), zh.index("let client = ")
    zh = zh[:start] + ZH_DATA + zh[end:]
    for old, new in JS:
        if old not in zh:
            raise SystemExit(f"English text not found, update scripts/build_zh_page.py:\n{old[:120]}")
        zh = zh.replace(old, new)
    # Chinese headings: use a heavy CJK face (Archivo Black has no Chinese glyphs, so they'd fall back thin).
    zh = zh.replace("</style>", "  h1, h2 { font-family: \"PingFang SC\", \"Noto Sans CJK SC\", \"Noto Sans SC\", \"Microsoft YaHei\", sans-serif; font-weight: 800; }\n  h1 { letter-spacing: -.01em; line-height: 1.12; }\n</style>", 1)
    # A line break inside Chinese text renders as a stray space; join those lines.
    zh = re.sub(r"(?<=[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef])\n\s+", "", zh)
    ZH.parent.mkdir(parents=True, exist_ok=True)
    ZH.write_text(zh, encoding="utf-8")
    print(f"wrote {ZH}")


if __name__ == "__main__":
    main()
