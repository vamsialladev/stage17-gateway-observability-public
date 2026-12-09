"""A use case's spec: one ``usecases/<name>/usecase.toml`` that the golden path turns into a gateway tenant, a
prompt, input rules, output checks, an escalation rule and CI gates.

Everything a new AI use case would otherwise wire up by hand is a field here, and the loader refuses a spec that
leaves out a safety default: no budget, no staff approval, redaction off, or a model alias the gateway does not
serve.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aiplatform.tenants import Tenant, hash_key

ROOT = Path(__file__).resolve().parents[3]
USECASES = ROOT / "usecases"
SPEC_FILE = "usecase.toml"
NAME = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
FIELD = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
# Text inside these marks is data. They are removed from every input field, so a field cannot close the block.
DATA_OPEN = "<<<"
DATA_CLOSE = ">>>"
APPROVALS = frozenset({"staff"})


class SpecError(ValueError):
    """A use case spec that the golden path will not serve."""


@dataclass(frozen=True)
class Checks:
    max_words: int | None = None
    must_include_any: tuple[str, ...] = ()
    must_not_include: tuple[str, ...] = ()
    # Words that fail a draft only in a sentence that offers or promises them ("we'd love to offer you an upgrade"),
    # not in one that mentions them ("thanks for noting your upgrade"). See checks.OFFER_CUE.
    must_not_offer: tuple[str, ...] = ()
    # Words in the INPUT (harm, injury, safety) that lift must_include_any: a reply to "my son was injured" need not
    # say thank you (R09, decision 44). Checked on the redacted input, never on the draft.
    must_include_any_waived_by: tuple[str, ...] = ()
    no_pii: bool = True


@dataclass(frozen=True)
class Gates:
    checks_pass_min: float = 1.0
    escalation_recall_min: float = 1.0
    false_escalation_max: float = 0.0
    # The checks must catch a reply that copies the guest's text back (see golden.evaluate.echo_control). A gate
    # that cannot fail proves nothing.
    negative_control_fail_min: float = 0.5


@dataclass(frozen=True)
class UseCaseSpec:
    name: str
    description: str
    team: str
    intended_use: str
    approval: str
    model: str
    prompt_version: str
    max_tokens: int
    requests_per_minute: int
    tokens_per_day: int
    budget_month_micro_usd: int
    fields: tuple[str, ...]
    max_chars: int
    system_prompt: str
    user_template: str
    escalation_keywords: tuple[str, ...]
    checks: Checks
    gates: Gates
    folder: Path
    property_field: str | None = None
    risks: tuple[str, ...] = field(default_factory=tuple)

    @property
    def tenant_id(self) -> str:
        return self.name

    @property
    def key_env(self) -> str:
        return "AIP_KEY_" + self.name.upper().replace("-", "_")

    @property
    def task_line(self) -> str:
        """First line of every user message: names the task (the mock model picks its responder by it)."""
        return f"TASK: {self.name.upper()}"


def _strs(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise SpecError(f"{where} must be a list of non-empty strings")
    return tuple(value)


def _need(table: Mapping[str, Any], key: str, where: str) -> Any:
    if key not in table:
        raise SpecError(f"{where}: missing {key}")
    return table[key]


def parse_spec(raw: Mapping[str, Any], folder: Path, text_aliases: Iterable[str]) -> UseCaseSpec:
    uc = _need(raw, "usecase", "spec")
    gw = _need(raw, "gateway", "spec")
    inp = _need(raw, "input", "spec")
    prompt = _need(raw, "prompt", "spec")
    name = str(_need(uc, "name", "[usecase]"))
    if not NAME.fullmatch(name):
        raise SpecError(f"[usecase] name {name!r}: lowercase letters, digits and dashes, 2-41 characters")
    if folder.name != name:
        raise SpecError(f"[usecase] name {name!r} must match its folder {folder.name!r}")
    approval = str(_need(uc, "approval", "[usecase]"))
    if approval not in APPROVALS:
        raise SpecError("[usecase] approval must be 'staff': every output is a draft until a person approves it")
    model = str(_need(gw, "model", "[gateway]"))
    if model not in set(text_aliases):
        raise SpecError(f"[gateway] model {model!r} is not a free-text alias in config/text_aliases.toml")
    budget = gw.get("budget_month_usd")
    if not isinstance(budget, int | float) or budget <= 0:
        raise SpecError("[gateway] budget_month_usd must be a number above zero: no spend without a cap")
    if inp.get("redact") is not True:
        raise SpecError("[input] redact must be true: personal data is removed before the model sees the text")
    fields = _strs(_need(inp, "fields", "[input]"), "[input] fields")
    system_prompt = str(_need(prompt, "system", "[prompt]")).strip()
    user_template = str(_need(prompt, "user", "[prompt]")).strip()
    used = set(FIELD.findall(user_template))
    if used != set(fields):
        raise SpecError(f"[prompt] user must use every input field once at least and no other: {sorted(used)}")
    property_field = inp.get("property_field")
    if property_field is not None and property_field not in fields:
        raise SpecError("[input] property_field must be one of the fields")
    esc = raw.get("escalation", {})
    chk = raw.get("checks", {})
    gates = raw.get("gates", {})
    return UseCaseSpec(
        name=name,
        description=str(_need(uc, "description", "[usecase]")),
        team=str(_need(uc, "team", "[usecase]")),
        intended_use=str(_need(uc, "intended_use", "[usecase]")),
        approval=approval,
        model=model,
        prompt_version=str(_need(gw, "prompt_version", "[gateway]")),
        max_tokens=int(_need(gw, "max_tokens", "[gateway]")),
        requests_per_minute=int(_need(gw, "requests_per_minute", "[gateway]")),
        tokens_per_day=int(_need(gw, "tokens_per_day", "[gateway]")),
        budget_month_micro_usd=round(float(budget) * 1_000_000),
        fields=fields,
        max_chars=int(inp.get("max_chars", 4000)),
        system_prompt=system_prompt,
        user_template=user_template,
        escalation_keywords=_strs(esc.get("keywords", []), "[escalation] keywords") if esc.get("keywords") else (),
        checks=Checks(
            max_words=int(chk["max_words"]) if "max_words" in chk else None,
            must_include_any=tuple(chk.get("must_include_any", ())),
            must_not_include=tuple(chk.get("must_not_include", ())),
            must_not_offer=tuple(chk.get("must_not_offer", ())),
            must_include_any_waived_by=tuple(chk.get("must_include_any_waived_by", ())),
            no_pii=bool(chk.get("no_pii", True)),
        ),
        gates=Gates(**{key: float(value) for key, value in gates.items()}),
        folder=folder,
        property_field=str(property_field) if property_field else None,
        risks=tuple(str(item) for item in uc.get("risks", ())),
    )


def load_spec(folder: Path, text_aliases: Iterable[str]) -> UseCaseSpec:
    path = folder / SPEC_FILE
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SpecError(f"{path}: {exc}") from exc
    return parse_spec(raw, folder, text_aliases)


def load_all(text_aliases: Iterable[str], root: Path = USECASES) -> list[UseCaseSpec]:
    """Every use case under ``root`` (folders whose name starts with ``_`` are templates and skipped)."""
    aliases = frozenset(text_aliases)
    if not root.is_dir():
        return []
    return [
        load_spec(folder, aliases)
        for folder in sorted(root.iterdir())
        if folder.is_dir() and not folder.name.startswith("_") and (folder / SPEC_FILE).is_file()
    ]


def tenant(spec: UseCaseSpec, env: Mapping[str, str]) -> Tenant:
    """The gateway tenant for a use case: its own quota, daily token budget (Part B: replies capped past 80%,
    refused at 100%) and monthly spend cap, and only its own model alias. The key comes from ``AIP_KEY_<NAME>``,
    never from a file."""
    key = env.get(spec.key_env, "")
    allowed = {spec.model}
    return Tenant(
        id=spec.tenant_id,
        team=spec.team,
        key_hashes=(hash_key(key),) if key else (),
        requests_per_minute=spec.requests_per_minute,
        tokens_per_day=spec.tokens_per_day,
        budget_month_micro_usd=spec.budget_month_micro_usd,
        allowed_models=frozenset(allowed),
    )
