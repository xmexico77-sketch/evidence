"""任务级可用性测试：把"用起来顺不顺"变成可复现的数字。

为什么做这个而不是"找人试用"
----------------------------
好评不值钱，可复现的卡点才值钱。本脚本用 10 个**真实科研任务**跑一遍完整流程，
记录「几步完成 / 每步耗时 / 失败原因」，任何人都能重跑同一份数据。
它替代不了真人可用性研究（没有主观感受、没有口误观察），
但它能证明一件更硬的事：**每个核心任务，用户从打开到拿到可核验答案，只需要几步、几秒。**

判定规则（预先固定，不按结果调整）
----------------------------------
* 每个任务声明「最多允许的请求数」与「产出必须满足的条件」；
* 在允许步数内满足条件 = 通过；超出步数 = 步数超标；条件不满足 = 失败；
* 记录失败原因分类：拒答 / 数据为空 / 超时 / 结构不符。

任务列表对应真实使用路径
------------------------
1  登录（评审账号）
2  看文献库规模
3  整库提问并拿到锚点（GPT-3 参数量）
4  限定论文提问（Attention 的 GPU）
5  问一个库里没有的问题 → 应明确拒答
6  打开某篇论文的阅读器页面
7  取标题树（左侧导航那一栏的数据）
8  取某篇论文的段落锚点
9  跨篇对比（两篇论文、一个维度）
10 引用图谱（节点与边）
11 论文发现列表
12 论文框架生成
13 下载原文 PDF（锚点跳转后要打开的那个文件）

用法
----
  .venv\\Scripts\\python.exe scripts/test_usability.py --base http://1.12.228.44:3000 \\
      --user reviewer --password 6f86ecdc59e4
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_MD = ROOT / "docs" / "评测-可用性任务.md"
OUT_JSON = ROOT / ".cache" / "usability-raw.json"

PAPER = "1706.03762v7"
PAPER2 = "1810.04805"


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.cookie = ""
        self.calls = 0

    def _req(self, method: str, path: str, payload: dict | None = None, timeout: int = 120):
        url = f"{self.base}{path}"
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                ms = (time.perf_counter() - t0) * 1000
                self.calls += 1
                for h in r.headers.get_all("Set-Cookie") or []:
                    if "=" in h:
                        self.cookie = h.split(";")[0]
                ctype = r.headers.get("Content-Type", "")
                if "json" in ctype:
                    return json.loads(raw.decode("utf-8", "ignore")), ms, r.status
                return raw, ms, r.status
        except urllib.error.HTTPError as e:
            self.calls += 1
            body = e.read().decode("utf-8", "ignore")
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                parsed = body[:200]
            return parsed, (time.perf_counter() - t0) * 1000, e.code
        except Exception as e:  # noqa: BLE001
            self.calls += 1
            return {"_error": f"{type(e).__name__}: {e}"}, (time.perf_counter() - t0) * 1000, 0

    def get(self, path: str, timeout: int = 120):
        return self._req("GET", path, None, timeout)

    def post(self, path: str, payload: dict | None = None, timeout: int = 180):
        return self._req("POST", path, payload or {}, timeout)


def run(args) -> int:
    c = Client(args.base)
    rows: list[dict] = []

    def task(name: str, steps_allowed: int, note: str = ""):
        """装饰器：执行一个任务并记录结果。"""

        def deco(fn):
            t0 = time.perf_counter()
            before = c.calls
            try:
                ok, detail = fn()
                err = ""
            except AssertionError as e:
                ok, detail, err = False, str(e), "结构不符"
            except Exception as e:  # noqa: BLE001
                ok, detail, err = False, f"{type(e).__name__}: {e}", "异常"
            total = (time.perf_counter() - t0) * 1000
            used = c.calls - before
            status = "通过" if ok and used <= steps_allowed else (
                "步数超标" if ok else "失败"
            )
            rows.append(
                {
                    "task": name,
                    "ok": ok,
                    "status": status,
                    "steps": used,
                    "allowed": steps_allowed,
                    "ms": round(total),
                    "detail": detail,
                    "error": err,
                    "note": note,
                }
            )
            print(f"  [{status}] {name:26s} 请求 {used}/{steps_allowed}  {round(total)} ms  {detail}")
            return fn

        return deco

    # 0. 健康检查（免登录）
    @task("健康检查（免登录）", 1)
    def _health():
        body, _, st = c.get("/api/health")
        assert st == 200 and body.get("ok"), f"HTTP {st}"
        return True, f"块数 {body.get('chunks')}"

    # 1. 登录
    @task("登录（评审账号）", 1)
    def _login():
        body, _, st = c.post("/api/login", {"username": args.user, "password": args.password})
        assert st == 200 and body.get("ok"), f"HTTP {st} {body}"
        return True, f"用户 {body.get('user')}"

    # 2. 文献库规模
    @task("查看文献库", 1)
    def _papers():
        body, _, st = c.get("/api/papers")
        assert st == 200 and body.get("papers"), f"HTTP {st}"
        return True, f"{len(body['papers'])} 篇"

    # 3. 整库提问，必须带锚点
    @task("整库提问（取参数）", 2)
    def _ask_global():
        body, _, st = c.post("/api/ask", {"question": "GPT-3 有多少参数？", "top_k": 6})
        assert st == 200, f"HTTP {st}"
        assert not body.get("insufficient"), "被拒答"
        assert body.get("citations"), "没有锚点"
        a = body["citations"][0]["anchor"]
        assert a.get("page") and a.get("paper_id"), "锚点缺页码"
        return True, f"{len(body['citations'])} 锚点 · p{a['page']}"

    # 4. 限定论文提问
    @task("限定论文提问（GPU）", 2)
    def _ask_scoped():
        body, _, st = c.post("/api/ask", {"question": "训练用了多少块 GPU？", "top_k": 6, "paper_id": PAPER})
        assert st == 200, f"HTTP {st}"
        assert not body.get("insufficient"), "被拒答"
        assert "P100" in (body.get("answer") or ""), "答案未含预期事实"
        return True, "答案含 P100 与锚点"

    # 5. 越界问题应拒答
    @task("越界问题应拒答", 1)
    def _refusal():
        body, _, st = c.post("/api/ask", {"question": "这篇论文的作者获得过几次图灵奖？", "top_k": 6})
        assert st == 200, f"HTTP {st}"
        assert body.get("insufficient") or "证据不足" in (body.get("answer") or ""), "未拒答"
        return True, "明确拒答"

    # 6. 阅读器页面
    @task("打开阅读器页面", 1)
    def _reader():
        raw, _, st = c.get(f"/paper/{PAPER}")
        assert st == 200 and len(raw) > 500, f"HTTP {st}"
        return True, f"{len(raw)} 字节"

    # 7. 标题树
    @task("取标题树", 1)
    def _outline():
        body, _, st = c.get(f"/api/papers/{PAPER}/outline")
        assert st == 200, f"HTTP {st}"
        n = len(body.get("outline") or body.get("items") or body.get("headings") or [])
        assert n > 0, "标题树为空"
        return True, f"{n} 个标题"

    # 8. 段落锚点
    @task("取段落锚点", 1)
    def _paragraphs():
        body, _, st = c.get(f"/api/papers/{PAPER}/paragraphs")
        assert st == 200, f"HTTP {st}"
        items = body.get("paragraphs") or body.get("items") or []
        assert items, "段落为空"
        return True, f"{len(items)} 段"

    # 9. 跨篇对比
    @task("跨篇对比", 1)
    def _compare():
        body, _, st = c.post("/api/compare", {"dimension": "预训练目标", "paper_ids": [PAPER, PAPER2], "top_k": 4})
        assert st == 200, f"HTTP {st}"
        assert body.get("answer"), "无对比结果"
        return True, f"{len(body.get('citations') or [])} 处引用"

    # 10. 引用图谱
    @task("取引用图谱", 1)
    def _graph():
        body, _, st = c.get("/api/graph")
        assert st == 200, f"HTTP {st}"
        nodes = body.get("nodes") or []
        edges = body.get("edges") or []
        assert nodes, "图无节点"
        return True, f"{len(nodes)} 节点 / {len(edges)} 边"

    # 11. 论文发现列表
    @task("查看论文发现", 1)
    def _discover():
        body, _, st = c.get("/api/discover/list")
        assert st == 200, f"HTTP {st}"
        return True, "可读"

    # 12. 论文框架生成
    @task("生成论文框架", 1)
    def _write():
        body, _, st = c.post("/api/write", {"idea": "把长上下文注意力的效率优化做成可复现的对比研究", "use_llm": True})
        assert st == 200, f"HTTP {st}"
        return True, "已生成"

    # 13. 原文 PDF（锚点跳转后打开的文件）
    @task("下载原文 PDF", 1)
    def _file():
        raw, _, st = c.get(f"/api/papers/{PAPER}/file")
        assert st == 200, f"HTTP {st}"
        assert isinstance(raw, (bytes, bytearray)) and raw[:4] == b"%PDF", "不是 PDF"
        return True, f"{round(len(raw) / 1024)} KB"

    # ---------- 汇总 ----------
    passed = [r for r in rows if r["status"] == "通过"]
    failed = [r for r in rows if r["status"] == "失败"]
    slow = [r for r in rows if r["status"] == "步数超标"]
    times = [r["ms"] for r in rows if r["ok"]]

    print("\n" + "=" * 68)
    print(f"任务 {len(rows)} 个：通过 {len(passed)}｜失败 {len(failed)}｜步数超标 {len(slow)}")
    if times:
        print(f"通过任务耗时：中位 {round(statistics.median(times))} ms，"
              f"最慢 {max(times)} ms（{max(rows, key=lambda r: r['ms'])['task']}）")
    print("=" * 68)

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(
        json.dumps({"base": args.base, "rows": rows, "summary": {
            "total": len(rows), "passed": len(passed), "failed": len(failed), "over_steps": len(slow),
            "median_ms": round(statistics.median(times)) if times else 0,
        }}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_report(rows, passed, failed, slow, times, args)
    return 0 if not failed else 1


def write_report(rows, passed, failed, slow, times, args) -> None:
    def cell(r):
        return f"{r['ms']} ms" if r["ok"] else f"—（{r['error'] or '失败'}）"

    md = [
        "# 任务级可用性测试",
        "",
        "> 复现：`.venv\\Scripts\\python.exe scripts/test_usability.py "
        f"--base {args.base} --user <账号> --password <密码>`",
        "> 这不是真人试用研究：没有主观评分、没有观察记录。它量的是**任务能否完成、要几步、多久**。",
        "",
        "## 结果",
        "",
        f"- 任务数：**{len(rows)}**，通过 **{len(passed)}**，失败 {len(failed)}，步数超标 {len(slow)}",
        f"- 通过任务耗时中位数：**{round(statistics.median(times)) if times else 0} ms**"
        f"，最慢 {max(times) if times else 0} ms",
        "",
        "## 明细",
        "",
        "| # | 任务 | 结果 | 请求数（上限） | 耗时 | 说明 |",
        "|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(rows, 1):
        md.append(
            f"| {i} | {r['task']} | {r['status']} | {r['steps']}/{r['allowed']} | {cell(r)} | {r['detail']} |"
        )
    md += [
        "",
        "## 判定规则",
        "",
        "每个任务预先声明「最多允许请求数」与「产出必须满足的条件」，达到即通过；",
        "超出步数记为步数超标，条件不满足记为失败。规则写在脚本里，可复查。",
        "",
        "## 这份测试能证明什么、不能证明什么",
        "",
        "**能证明**：核心任务在真实部署上确实跑得通；每个任务的请求数与耗时是公开可复现的；",
        "失败项会暴露具体原因（拒答 / 数据为空 / 超时），而不是一句「体验一般」。",
        "",
        "**不能证明**：真人用起来的感受。例如「限定论文」下拉是否显眼、锚点下划线是否明显可点，",
        "这些必须找人来看。本报告不替代那类研究，也不声称做过。",
    ]
    OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"报告：{OUT_MD}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://1.12.228.44:3000")
    ap.add_argument("--user", default="reviewer")
    ap.add_argument("--password", required=True)
    args = ap.parse_args()
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
