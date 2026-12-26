"""生成《评审速览》：一页 A4，说人话。

第一版做成了表格堆：四张表、每格都是「做法/结果」的官腔，读起来像招标文件。
评审一天看几十份，这种版式只会让人更累。这一版改成散文体：

* 先说为什么做（一句话说清痛点）；
* 再说做了什么（三句，不列功能清单）；
* 数字不用表格，每个数字配一句「怎么测出来的」；
* 主动写两句「我不如别人的地方」；
* 最后给试用的路，四条。

版式目标：一页 A4，30 秒读完。

用法：
  .venv\\Scripts\\python.exe scripts/build_brief.py
  然后用 LibreOffice Kit 转 PDF（docs/评审速览.pdf）
"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "评审速览.docx"

ACCENT = RGBColor(0x1F, 0x6F, 0xEB)
GREY = RGBColor(0x5A, 0x60, 0x6B)


def set_font(run, size=10, bold=False, color=None) -> None:  # noqa: ANN001
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.name = "微软雅黑"
    run._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
    if color is not None:
        run.font.color.rgb = color


def rich(doc, text: str, size=9.6, color=None, space=4, indent=0.0, line=1.13):  # noqa: ANN001
    """支持 **加粗** 的段落。"""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(space)
    p.paragraph_format.line_spacing = line
    if indent:
        p.paragraph_format.left_indent = Cm(indent)
    for i, seg in enumerate(text.split("**")):
        if not seg:
            continue
        set_font(p.add_run(seg), size=size, bold=(i % 2 == 1), color=color)


def head(doc, text: str) -> None:  # noqa: ANN001
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(3)
    set_font(p.add_run(text), size=11, bold=True, color=ACCENT)


def build() -> int:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.top_margin, sec.bottom_margin = Cm(1.7), Cm(1.4)
    sec.left_margin = sec.right_margin = Cm(2.0)

    style = doc.styles["Normal"]
    style.font.name = "微软雅黑"
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")

    # —— 抬头
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(1)
    set_font(p.add_run("证源 Evidence"), size=17, bold=True)
    rich(doc,
         "带段落级锚点溯源的科研助手 Agent　·　第九届传智杯 AI 大模型创新应用挑战赛 · 国赛　·　"
         "广东省赛三等奖，晋级全国总决赛",
         size=8.6, color=GREY, space=10)

    # —— 为什么做
    head(doc, "先说为什么做这个")
    rich(doc,
         "大模型读论文，答得又快又漂亮。问题是它给你一个数字时，你没法确认那是不是原文里写的——"
         "于是你还得自己翻回第 7 页找。证源只解决这一件事：**每个结论都能点回原文的某一页、"
         "某个段落框**，点不回去就直说答不出。")

    # —— 做了什么
    head(doc, "做成了什么")
    rich(doc,
         "上传 PDF 后，系统自己解析版式（双栏、标题树、参考文献，不靠模板），"
         "你中文提问、它去英文原文里找，回答里的每个 [E1] 都挂在具体坐标上。"
         "答不出会拒答并告诉你最高相关度；点引用能跳回阅读器，那一行被高亮。"
         "答案里的每个数字还会与引用原文逐个核对，对不上就判自检不通过。"
         "另外还有对比、图谱、发现、框架生成等功能。")

    # —— 数字
    head(doc, "几个数字，都是自己跑出来的")
    rich(doc,
         "**29 条引用，我逐条回原文核对过。** 引用的原文片段在标注页面上的比例是 27/29"
         "（两条没对上的：一条块跨了页，放宽一页就是 28/29；另一条是公式片段在文本提取里对不上），"
         "坐标全部落在标注的段落框里——这一步是打开 PDF 机械比对的，不是我看一眼点头。",
         indent=0.4, space=4)
    rich(doc,
         "**跟普通 RAG 比，我多答对两三题，但没到能吹的地步。** 同一个检索器、同一个模型、"
         "同样的证据，唯一区别是有没有约束：三次运行证源都是 13/15，基线 10–11/15，越界题的幻觉率两边都是 0。"
         "说人话就是——提示词里加一句「没答案就说没答案」，本来就能挡掉大部分胡编。"
         "约束真正换来的是**可核验**：我的答案每条引用能查，基线一条都没有。",
         indent=0.4, space=4)
    rich(doc,
         "**14 个核心任务，在真实服务器上跑了一遍，14 个都通，中位数 1.9 秒。**"
         "第一轮还测出一个难看的数：整库提问 80 秒。查下来是 2G 内存里重排模型冷启动被 swap 拖慢，"
         "加了每 10 分钟一次的轻量预热才压到 4 秒。这种坑读代码看不出来。",
         indent=0.4, space=4)

    # —— 短板
    head(doc, "我不如别人的地方")
    rich(doc,
         "Consensus 的引用更细——鼠标悬停就能看原句，还标了有没有用过全文；"
         "Elicit 的系统综述和结构化抽取，我根本没有。我的语料只有 22 篇，人家是百万级。"
         "所以我不说「全面超越」，只说一句能验证的话：**在中文提问、私有部署、"
         "PDF 坐标级回跳这三个前提下，它给你一条自己能复核的证据链**。")

    # —— 试用
    head(doc, "想自己试的话")
    rich(doc, "演示站　http://1.12.228.44:3000　（账号 reviewer，密码见提交材料）",
         indent=0.4, space=3)
    rich(doc, "视频　　bilibili.com/video/BV1Dcxy66EnQ/　（5 分 21 秒，含 Agent 轨迹那段）",
         indent=0.4, space=3)
    rich(doc, "源码　　github.com/xmexico77-sketch/evidence",
         indent=0.4, space=3)
    rich(doc,
         "30 秒上手：首页问「GPT-3 有多少参数？」，看答案后面的 [E2]，点「在原文中查看」——"
         "会跳到 PDF 第 5 页把那一行框出来。",
         indent=0.4, space=8)

    # —— 落款
    rich(doc,
         "上面每个数字都能自己跑：bench_anchors.py（锚点）、bench_baseline.py（对照）、"
         "test_usability.py（可用性）、verify_all.py（18 组断言）。"
         "已知限制也写在仓库里：语料 22 篇、认证是演示级、没做同题人工盲评。",
         size=8.6, color=GREY, space=0)

    doc.save(OUT)
    print(f"已生成 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(build())
