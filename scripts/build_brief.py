"""生成《评审速览》：一页 A4，30 秒能读完。

为什么单独做一页
----------------
作品介绍 5 页、技术文档 22 页，评委未必有时间逐页读。这一页只回答三个问题：
做了什么、凭什么可信、和别人比差在哪。所有数字都来自仓库里可复现的实验脚本。

版式约束：必须压在一页内。为此字号偏小（正文 9.5pt）、边距收窄，
表格列宽固定，文本全部短句。

用法：
  .venv\\Scripts\\python.exe scripts/build_brief.py         # 生成 docx
  然后用 LibreOffice Kit 转 PDF（见 docs/评审速览.pdf）
"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "评审速览.docx"

ACCENT = RGBColor(0x1F, 0x6F, 0xEB)
GREY = RGBColor(0x55, 0x5B, 0x66)


def set_font(run, size=9.5, bold=False, color=None) -> None:  # noqa: ANN001
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.name = "微软雅黑"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
    if color is not None:
        run.font.color.rgb = color


def para(doc, text: str, size=9.5, bold=False, color=None, space=2, align=None) -> None:  # noqa: ANN001
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(space)
    p.paragraph_format.line_spacing = 1.12
    if align is not None:
        p.alignment = align
    set_font(p.add_run(text), size=size, bold=bold, color=color)



def rich_para(doc, text: str, size=9.5, color=None, space=2) -> None:  # noqa: ANN001
    """支持 **加粗** 的段落：按 ** 切分，奇数段加粗。"""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(space)
    p.paragraph_format.line_spacing = 1.08
    parts = text.split("**")
    for i, seg in enumerate(parts):
        if not seg:
            continue
        set_font(p.add_run(seg), size=size, bold=(i % 2 == 1), color=color)


def h(doc, text: str, size=10.5) -> None:  # noqa: ANN001
    para(doc, text, size=size, bold=True, color=ACCENT, space=3)


def table(doc, headers, rows, widths) -> None:  # noqa: ANN001
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, w in enumerate(widths):
        for cell in t.columns[i].cells:
            cell.width = Cm(w)
    for i, htext in enumerate(headers):
        cell = t.rows[0].cells[i]
        cell.text = ""
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        set_font(p.add_run(htext), size=8.6, bold=True)
    for row in rows:
        cells = t.add_row().cells
        for i, val in enumerate(row):
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.05
            set_font(p.add_run(str(val)), size=8.4)


def build() -> int:
    doc = Document()

    # 页面：A4，窄边距
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.top_margin = Cm(1.4)
    sec.bottom_margin = Cm(1.2)
    sec.left_margin = Cm(1.6)
    sec.right_margin = Cm(1.6)

    style = doc.styles["Normal"]
    style.font.name = "微软雅黑"
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")

    # 标题
    para(doc, "证源 Evidence · 评审速览", size=15, bold=True, space=1)
    para(doc,
         "带段落级锚点溯源的科研助手 Agent ｜ 第九届传智杯 AI 大模型创新应用挑战赛 · 国赛 ｜ "
         "广东省赛区三等奖 · 晋级全国总决赛",
         size=8.6, color=GREY, space=5)

    # 一句话
    h(doc, "一句话")
    rich_para(doc,
         "大模型读论文的问题是「流畅、自信、可能是错的」。证源的做法是：每个结论都必须能点回原文的"
         "**某一页、某个段落框**；点不回去就不作答。",
         size=9.5, space=5)

    # 三组可验证证据
    h(doc, "凭什么可信：四组证据，脚本都在仓库里，任何人可复现")
    table(
        doc,
        ["证据", "做法", "结果"],
        [
            ["① 锚点可核验",
             "对系统给出的 28 条引用，打开 PDF 机械比对：片段是否真在标注页、坐标是否落在段落框内",
             "严格 27/28；放宽一页 28/28；坐标命中 27/27"],
            ["② 与普通 RAG 对照",
             "同一检索器、同一模型、同一证据，唯一差别是答案环节有无约束（15 可答 + 10 越界）",
             "可答 60% vs 67%；越界幻觉双方 0；引用合规 80% vs 无引用"],
            ["③ 任务级可用性",
             "14 个核心任务在真实部署上跑一遍，记录请求数、耗时、失败原因",
             "14/14 通过；耗时中位 1.9 秒（首轮曾暴露 80 秒冷启动，已修）"],
            ["④ 自动验收",
             "18 组断言覆盖解析、检索、抗幻觉、Agent、限速、图谱、发现、写作、部署",
             "全部通过；GitHub Actions 每次提交自动跑"],
        ],
        widths=[2.6, 8.0, 6.2],
    )
    rich_para(doc,
         "特别说明：② 给的是一个**负结果**——越界题的幻觉率双方都是 0，说明"
         "「加点提示词就能不胡编」。约束真正换来的是**可核验性**，不是更少幻觉。这一点如实写在报告里。",
         size=8.4, color=GREY, space=5)

    # 差异化
    h(doc, "和商业科研 AI 比，差异在哪（已核实到官方文档）")
    table(
        doc,
        ["能力", "商业工具（Consensus / Elicit）", "证源"],
        [
            ["引用可核验",
             "Consensus 支持悬停看原句、标注是否用过全文",
             "给到「页 + 段落框」坐标，点开在原生版式高亮"],
            ["证据不足时",
             "产品逻辑偏向尽量给出分析",
             "相关性闸门直接拒答，并给出最高相关度"],
            ["语料与部署",
             "百万级文献库、订阅制、闭源",
             "本地 22 篇可自行扩库；2 核 2G、约 52 元/月即可私有部署，代码开源"],
            ["已知短板",
             "Elicit 有系统综述与结构化抽取；Consensus 有 claim 级证据强度表",
             "这两项我们没有，如实列出，不假装全面超越"],
        ],
        widths=[2.6, 7.0, 7.2],
    )
    rich_para(doc,
         "定位因此收窄成一句可验证的话：**在中文场景、私有部署、PDF 坐标级回跳这三个约束下，"
         "给出一条可自行复核的证据链**。",
         size=8.4, color=GREY, space=5)

    # 怎么试
    h(doc, "怎么试（3 分钟）")
    table(
        doc,
        ["入口", "地址 / 账号"],
        [
            ["在线演示", "http://1.12.228.44:3000 ｜ 账号 reviewer ｜ 密码见提交材料"],
            ["演示视频（5 分 21 秒）", "https://www.bilibili.com/video/BV1Dcxy66EnQ/"],
            ["源码与技术文档", "https://github.com/xmexico77-sketch/evidence"],
            ["30 秒上手", "首页问「GPT-3 有多少参数？」→ 看答案后的 [E2] → 点「在原文中查看」跳回原文"],
        ],
        widths=[3.2, 13.6],
    )

    # 复现
    h(doc, "复现全部数字")
    para(doc,
         "python scripts/bench_anchors.py --rebuild ｜ python scripts/bench_baseline.py ｜ "
         "python scripts/test_usability.py --password <评审密码> ｜ python scripts/verify_all.py",
         size=8.5, space=4)
    para(doc,
         "已知限制（如实）：语料仅 22 篇；无系统综述工作流；未做同题人工盲评；"
         "认证为演示级（明文密码、无限速以外的防护）。完整清单见仓库 docs/交接说明.md。",
         size=8.5, color=GREY, space=0)

    doc.save(OUT)
    print(f"已生成 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(build())
