"""The knowledge assistant's request path (Project 1) through the gateway, traced end to end.

    invoke_workflow knowledge-answer
    ├── retrieval hotel-policy-docs        (keyword search, Project 1's retriever)
    └── gateway.request                    (the gateway's span, joined through traceparent)
        └── chat <model>                   (one span per provider attempt)

The prompt is Project 1's (``p1_prompt``). No source found: refuse without calling a model, as Project 1 does.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from opentelemetry.trace import Tracer

from aiplatform import telemetry as t
from aiplatform.workflows import p1_prompt
from aiplatform.workflows.client import GatewayClient
from aiplatform.workflows.spans import step

Search = Callable[[str, str, int], Sequence[Mapping[str, Any]]]

WORKFLOW = "knowledge-answer"
DATA_SOURCE = "hotel-policy-docs"


@dataclass(frozen=True)
class KnowledgeSettings:
    model: str = "assistant-default"
    prompt_version: str = "p1-answer@1"
    top_k: int = 5
    max_tokens: int = 1000
    cache_mode: str = "off"
    # Part C lever 1: ask the provider to cache Project 1's system prompt (one per property). Off by default: it
    # costs more than it saves below about 47 questions per property per day (docs/results/part-c-offline.md).
    prompt_cache: bool = False


@dataclass(frozen=True)
class KnowledgeAnswer:
    text: str
    found: bool
    status: int
    citations: list[dict[str, Any]] = field(default_factory=list)
    retrieved: list[dict[str, Any]] = field(default_factory=list)
    trace_id: str | None = None
    request_id: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    cache_status: str | None = None
    error_code: str | None = None
    retry_after: int | None = None


def cited(text: str, chunks: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    numbers = sorted({int(n) for n in re.findall(r"\[(\d+)\]", text) if 0 < int(n) <= len(chunks)})
    return [{"n": n, **chunks[n - 1]} for n in numbers]


def is_refusal(text: str, citations: Sequence[Mapping[str, Any]]) -> bool:
    """Project 1's rule: the fixed sentence with no cited answer around it."""
    if p1_prompt.NOT_FOUND not in text:
        return False
    rest = re.sub(r"\[\d+\]", "", text.replace(p1_prompt.NOT_FOUND, "")).strip()
    return not citations or len(rest) < 20


class KnowledgeWorkflow:
    def __init__(
        self,
        client: GatewayClient,
        search: Search,
        tracer: Tracer,
        settings: KnowledgeSettings | None = None,
        docs_fingerprint: Callable[[], str] | None = None,
    ) -> None:
        self.client = client
        self.search = search
        self.tracer = tracer
        self.settings = settings or KnowledgeSettings()
        self.docs_fingerprint = docs_fingerprint

    def run(self, question: str, prop: str, user: str | None = None) -> KnowledgeAnswer:
        s = self.settings
        with step(
            self.tracer,
            f"{t.OPERATION_INVOKE_WORKFLOW} {WORKFLOW}",
            t.OPERATION_INVOKE_WORKFLOW,
            {t.AIP_WORKFLOW: WORKFLOW, t.AIP_PROPERTY: prop},
        ) as root:
            with step(
                self.tracer,
                f"{t.OPERATION_RETRIEVAL} {DATA_SOURCE}",
                t.OPERATION_RETRIEVAL,
                {t.GEN_AI_DATA_SOURCE_ID: DATA_SOURCE, t.GEN_AI_RETRIEVAL_TOP_K: s.top_k, t.AIP_PROPERTY: prop},
            ) as retrieval:
                chunks = [dict(c) for c in self.search(question, prop, s.top_k)]
                retrieval.set_attribute(t.AIP_RETRIEVAL_RESULTS, len(chunks))
                if self.docs_fingerprint is not None:
                    retrieval.set_attribute(t.AIP_DOCS_FINGERPRINT, self.docs_fingerprint()[:16])
            if not chunks:
                root.set_attribute(t.AIP_OUTCOME, t.OUTCOME_REFUSED)
                return KnowledgeAnswer(text=p1_prompt.NOT_FOUND, found=False, status=200)
            cache: dict[str, Any] = {"prompt": s.prompt_cache}
            if s.cache_mode != "off" and self.docs_fingerprint is not None:
                # Part C lever 2: answers are kept per property and per document set; new documents, new answers.
                cache.update({"property": prop, "documents": self.docs_fingerprint()[:64]})
            reply = self.client.chat(
                s.model,
                [("system", p1_prompt.system_prompt(prop)), ("user", p1_prompt.user_prompt(question, chunks))],
                s.max_tokens,
                s.prompt_version,
                cache_mode=s.cache_mode,
                user=user,
                cache=cache,
            )
            if not reply.ok:
                root.set_attribute(t.AIP_OUTCOME, t.OUTCOME_ERROR if reply.status >= 500 else t.OUTCOME_REFUSED)
                root.set_attribute(t.ERROR_TYPE, reply.error_code or "unknown_error")
                return KnowledgeAnswer(
                    text="",
                    found=False,
                    status=reply.status,
                    retrieved=chunks,
                    trace_id=reply.trace_id,
                    request_id=reply.request_id,
                    error_code=reply.error_code,
                    retry_after=reply.retry_after,
                )
            text = reply.content.strip()
            citations = cited(text, chunks)
            found = not is_refusal(text, citations)
            return KnowledgeAnswer(
                text=text,
                found=found,
                status=200,
                citations=citations if found else [],
                retrieved=chunks,
                trace_id=reply.trace_id,
                request_id=reply.request_id,
                usage=reply.usage,
                cache_status=str((reply.body.get("cache") or {}).get("status", "")),
            )
