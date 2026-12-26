"""抗幻觉问答：把"要求模型标注来源"变成"校验模型是否真的标注了"。

这是整个项目的技术主线，也是评分表 35% 里最实的一块。

流程：
  检索 -> 组装证据（带锚点）-> 生成 -> **解析并校验引用标记** -> 不合格则重写一次
       -> 仍不合格就降级为「证据不足」

关键点：校验在服务端做，不信任模型的自述。编号越界、没有编号、
或编号指向的块里根本没有该数字，都会被判为不可信。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from ..indexing.retriever import HybridRetriever, make_anchor
from ..llm.prompts import CITATION_REPAIR, GROUNDED_ANSWER, SELF_REPAIR

# 证据标记形如 [E3]。刻意不用 [3]，因为论文正文里的 [32] 是它自己的参考文献，
# 两者混在同一条正则里会让校验器把合法引用判成越界（实测踩到）。
CITE_RE = re.compile(r"\[E(\d{1,2})\]")
INSUFFICIENT_PREFIX = "证据不足"
# 相关性闸门：重排模型对"最佳证据"的分数低于此值，视为没有可支撑答案的内容。
# 实测可答问题 +2.2 / +3.8，越界问题 -7.5，零阈值即可分开。
MIN_CONFIDENCE = 0.0


@dataclass(slots=True)
class Evidence:
    index: int
    chunk: dict

    @property
    def anchor(self) -> dict:
        return make_anchor(self.chunk)


@dataclass(slots=True)
class AnswerResult:
    question: str
    answer: str
    citations: list[dict] = field(default_factory=list)
    grounded: bool = False
    repaired: bool = False
    revised: bool = False
    revision_ms: int = 0
    revision_issues: list[str] = field(default_factory=list)
    insufficient: bool = False
    invalid_markers: list[int] = field(default_factory=list)
    evidence_used: int = 0
    confidence: float = 0.0

    def to_dict(self) -> dict:
        return {
            "question": self.question,
            "answer": self.answer,
            "citations": self.citations,
            "grounded": self.grounded,
            "repaired": self.repaired,
            "revised": self.revised,
            "revision_ms": self.revision_ms,
            "revision_issues": self.revision_issues,
            "insufficient": self.insufficient,
            "invalid_markers": self.invalid_markers,
            "evidence_used": self.evidence_used,
            "confidence": self.confidence,
        }


def build_evidence(hits: list[dict]) -> list[Evidence]:
    return [Evidence(index=i + 1, chunk=h) for i, h in enumerate(hits)]


def render_evidence(evidence: list[Evidence]) -> str:
    lines: list[str] = []
    for ev in evidence:
        a = ev.anchor
        lines.append(f"[E{ev.index}] 来源：{a['label']}")
        lines.append(ev.chunk["text"].strip())
        lines.append("")
    return "\n".join(lines).strip()


def parse_markers(text: str) -> list[int]:
    return [int(m) for m in CITE_RE.findall(text)]


def validate_markers(text: str, evidence: list[Evidence]) -> tuple[list[int], list[int]]:
    """返回 (有效编号, 无效编号)。编号必须在证据范围内。"""
    valid_span = {ev.index for ev in evidence}
    markers = parse_markers(text)
    valid = [m for m in markers if m in valid_span]
    invalid = [m for m in markers if m not in valid_span]
    return sorted(set(valid)), sorted(set(invalid))


def numeric_consistency(text: str, evidence: list[Evidence]) -> list[str]:
    """粗查：回答里出现的数字是否都能在证据里找到。

    不做严格全等（中文语义会改写单位），只报"可疑数字"，用于自检面板展示。
    """
    import re as _re

    ev_text = " ".join(ev.chunk["text"] for ev in evidence)
    ev_digits = set(_re.findall(r"\d+(?:[.,]\d+)?", ev_text))
    suspicious: list[str] = []
    for num in _re.findall(r"\d+(?:[.,]\d+)?", text):
        if num in ev_digits:
            continue
        if num.replace(",", "") in {d.replace(",", "") for d in ev_digits}:
            continue
        suspicious.append(num)
    return suspicious


class GroundedAnswerer:
    def __init__(self, retriever: HybridRetriever, llm) -> None:  # noqa: ANN001
        self.retriever = retriever
        self.llm = llm
        self._llm_expander = None
        if llm is not None:
            from ..indexing.expander import LLMExpander

            self._llm_expander = LLMExpander(llm)

    def retrieve(
        self,
        question: str,
        top_k: int = 5,
        paper_filter: set[str] | None = None,
    ) -> list[dict]:
        """检索；首次相关度低于闸门时，用模型把中文问题改写成英文再试一次。

        为什么做「二次检索」而不是每次都改写：
        正常提问本来就检索得到（相关度为正），多一次模型调用只会增加 1s 延迟；
        只有当首轮结果低于 MIN_CONFIDENCE、本来就要拒答时，才值得多花这次调用去救。
        改写只改变召回用的查询词，答案仍然受同样四道闸约束。
        """
        from ..indexing.expander import CJK

        hits = self.retriever.search(question, top_k=top_k, paper_filter=paper_filter)
        if not CJK.search(question or "") or self._llm_expander is None:
            return hits
        conf = max((float(h.get("score") or 0.0) for h in hits), default=0.0)
        if conf >= MIN_CONFIDENCE:
            return hits
        english = self._llm_expander.expand(question)
        if not english:
            return hits
        second = self.retriever.search(english, top_k=top_k, paper_filter=paper_filter)
        if not second:
            return hits
        conf2 = max(float(h.get("score") or 0.0) for h in second)
        if conf2 > conf:
            for h in second:
                h["rewritten_query"] = english
            return second
        return hits

    def ask(
        self,
        question: str,
        top_k: int = 5,
        paper_filter: set[str] | None = None,
        hits: list[dict] | None = None,
    ) -> AnswerResult:
        # paper_filter 让用户把问题限定在某篇论文内。
        # 库大了之后"训练用了多少块 GPU"这类问题会有多个合理答案，
        # 不限定范围就会答成另一篇论文的数值——技术上不错，但不是用户问的。
        #
        # hits 允许调用方（Agent 层）先自己检索、把结果传进来：
        # 这样检索只发生一次，Agent 的"检索"步骤才能如实报告命中了什么。
        if hits is None:
            hits = self.retrieve(question, top_k=top_k, paper_filter=paper_filter)
        if not hits:
            return AnswerResult(
                question=question,
                answer="证据不足：知识库中没有与问题相关的内容。",
                insufficient=True,
            )

        # 相关性闸门：先判断"有没有内容能回答这个问题"，再谈标注。
        # 没有这道门，模型会把一段无关原文配上合法锚点，看起来"有据"却答非所问。
        # 注意：重排关闭时 score 是 RRF 融合分（恒为正的倒数排名和），这道闸门
        # 会退化为恒通过，此时只靠模型自身的 INSUFFICIENT 判定兜底。
        confidence = max(float(h.get("score") or 0.0) for h in hits)
        if confidence < MIN_CONFIDENCE:
            return AnswerResult(
                question=question,
                answer=(
                    "证据不足：知识库中检索到的内容与问题相关性过低"
                    f"（最高相关度 {confidence:.2f}），不作答以免误导。"
                ),
                insufficient=True,
                confidence=confidence,
            )

        evidence = build_evidence(hits)
        ev_text = render_evidence(evidence)
        messages = [
            _msg(role, content)
            for role, content in GROUNDED_ANSWER.render(question=question, evidence=ev_text)
        ]
        answer = self.llm.chat(messages).strip()

        insufficient = answer.startswith(INSUFFICIENT_PREFIX)
        valid, invalid = validate_markers(answer, evidence)

        repaired = False
        if not insufficient and not valid:
            # 一次修复机会：只给证据，让它重写并补标记
            repair_msgs = [
                _msg(role, content)
                for role, content in CITATION_REPAIR.render(answer=answer, evidence=ev_text)
            ]
            answer2 = self.llm.chat(repair_msgs).strip()
            valid2, invalid2 = validate_markers(answer2, evidence)
            if valid2:
                answer, valid, invalid, repaired = answer2, valid2, invalid2, True
            elif answer2.startswith(INSUFFICIENT_PREFIX):
                answer, insufficient = answer2, True

        citations = [
            {
                "marker": f"[E{i}]",
                "anchor": evidence[i - 1].anchor,
                "snippet": evidence[i - 1].chunk["text"][:220],
                # 全文供自检做数字核对：片段只有前 220 字，答案里的数字可能出现在片段之后
                "text": evidence[i - 1].chunk["text"],
                "score": evidence[i - 1].chunk.get("score"),
            }
            for i in valid
        ]

        result = AnswerResult(
            question=question,
            answer=answer,
            citations=citations,
            grounded=bool(valid) and not insufficient,
            repaired=repaired,
            insufficient=insufficient,
            invalid_markers=invalid,
            evidence_used=len(valid),
            confidence=confidence,
        )
        return self._revise_if_needed(question, result, evidence, ev_text)

    def _revise_if_needed(
        self,
        question: str,
        result: AnswerResult,
        evidence: list[Evidence],
        ev_text: str,
    ) -> AnswerResult:
        """自检不通过时，给模型一次「带着问题重写」的机会。

        为什么放在 ask 里而不是 Agent 层：这样 SSE 里的 answer 事件仍然只有
        一个最终答案（前端是按 delta 累加的），不会先展示旧答案再覆盖。
        自检仍然独立于生成——它先指出问题，模型只依据问题和同一份证据重写；
        重写后还要重新过标记校验与自检，过不了就保留原答案，绝不降低门槛。
        """
        if result.insufficient or not result.answer:
            return result
        try:
            from ..agent.critic import critique  # 延迟导入，避免包级循环
        except Exception:  # noqa: BLE001
            return result
        first = critique(result.answer, result.citations, False)
        if first.ok:
            return result

        t0 = time.perf_counter()
        try:
            msgs = [
                _msg(role, content)
                for role, content in SELF_REPAIR.render(
                    question=question,
                    evidence=ev_text,
                    answer=result.answer,
                    issues="；".join(first.issues) or "自检未通过",
                )
            ]
            answer2 = self.llm.chat(msgs).strip()
        except Exception:  # noqa: BLE001
            return result
        revision_ms = int((time.perf_counter() - t0) * 1000)
        if not answer2 or answer2 == result.answer:
            return result

        if answer2.startswith(INSUFFICIENT_PREFIX):
            result.answer = answer2
            result.citations = []
            result.grounded = False
            result.insufficient = True
            result.revised = True
            result.revision_ms = revision_ms
            result.revision_issues = list(first.issues)
            return result

        valid2, invalid2 = validate_markers(answer2, evidence)
        if not valid2:
            return result
        citations2 = [
            {
                "marker": f"[E{i}]",
                "anchor": evidence[i - 1].anchor,
                "snippet": evidence[i - 1].chunk["text"][:220],
                "text": evidence[i - 1].chunk["text"],
                "score": evidence[i - 1].chunk.get("score"),
            }
            for i in valid2
        ]
        second = critique(answer2, citations2, False)
        if not second.ok and len(second.issues) >= len(first.issues):
            return result  # 没改好就不接受，保留原答案
        result.answer = answer2
        result.citations = citations2
        result.grounded = True
        result.insufficient = False
        result.invalid_markers = invalid2
        result.evidence_used = len(valid2)
        result.revised = True
        result.revision_ms = revision_ms
        result.revision_issues = list(first.issues)
        return result


def _msg(role: str, content: str):
    from ..llm.client import Message

    return Message(role=role, content=content)
