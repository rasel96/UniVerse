"""
Curated TokenHarbor model catalog and allowlist.

All users can select any model in ``ALLOWED_CHAT_MODELS`` from the Chat UI.
Validating against this server-side allowlist prevents arbitrary model
injection while keeping display metadata in one place.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from app.config import settings


@dataclass(frozen=True)
class ModelSpec:
    id: str
    label: str
    short_label: str
    description: str
    badge: str
    tier: str  # free | balanced | flagship
    supports_vision: bool = False
    is_default: bool = False

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


_CATALOG: dict[str, ModelSpec] = {
    "deepseek-v4.1-flash:free": ModelSpec(
        id="deepseek-v4.1-flash:free",
        label="DeepSeek v4.1 Flash (Free)",
        short_label="DeepSeek Free",
        description="Fast, zero-cost bilingual answers for everyday university queries.",
        badge="Fast · Free",
        tier="free",
        supports_vision=False,
    ),
    "deepseek-v4.1-flash-1017": ModelSpec(
        id="deepseek-v4.1-flash-1017",
        label="DeepSeek v4.1 Flash 1017",
        short_label="DeepSeek 1017",
        description="Balanced bilingual reasoning with crisp tables and structured citations.",
        badge="Balanced",
        tier="balanced",
        supports_vision=False,
    ),
    "gpt-6-luna": ModelSpec(
        id="gpt-6-luna",
        label="GPT-6 Luna",
        short_label="GPT-6 Luna",
        description="Flagship reasoning for complex policy conflicts, nuance, and multimodal vision.",
        badge="Flagship · Vision",
        tier="flagship",
        supports_vision=True,
    ),
}


def allowed_models() -> list[ModelSpec]:
    """Return configured models in UI display order with ``is_default`` marked."""
    configured = settings.allowed_chat_model_list
    if not configured:
        configured = list(_CATALOG.keys())

    default_id = settings.default_chat_model.strip() or configured[0]
    if default_id not in configured:
        default_id = configured[0]

    specs: list[ModelSpec] = []
    for model_id in dict.fromkeys(configured):
        base = _CATALOG.get(model_id)
        if base is not None:
            specs.append(
                ModelSpec(
                    id=base.id,
                    label=base.label,
                    short_label=base.short_label,
                    description=base.description,
                    badge=base.badge,
                    tier=base.tier,
                    supports_vision=base.supports_vision,
                    is_default=(base.id == default_id),
                )
            )
        else:
            specs.append(
                ModelSpec(
                    id=model_id,
                    label=model_id,
                    short_label=model_id.split("/")[-1][:18],
                    description="TokenHarbor model.",
                    badge="Custom",
                    tier="balanced",
                    supports_vision=False,
                    is_default=(model_id == default_id),
                )
            )
    return specs


def default_model_id() -> str:
    models = allowed_models()
    for m in models:
        if m.is_default:
            return m.id
    return models[0].id


def resolve_chat_model(requested: str | None) -> ModelSpec:
    """Validate and resolve a user-chosen model ID; raises ValueError if disallowed."""
    models = allowed_models()
    by_id = {m.id: m for m in models}
    if not requested or not requested.strip():
        return by_id[default_model_id()]
    cleaned = requested.strip()
    if cleaned not in by_id:
        allowed_str = ", ".join(by_id.keys())
        raise ValueError(f"Unsupported model {cleaned!r}. Choose one of: {allowed_str}")
    return by_id[cleaned]


def fallback_chain(primary: str | None = None, *, tier: str = "smart") -> list[str]:
    """
    Build an ordered TokenHarbor model fallback list.

    - ``tier='vision'`` starts with ``VISION_MODEL`` (gpt-6-luna)
    - ``tier='fast'`` starts with ``FAST_MODEL`` (deepseek-v4.1-flash:free)
    - ``primary`` (user-selected chat model) always goes first when supplied.
    """
    ordered: list[str] = []
    if primary and primary.strip():
        ordered.append(primary.strip())
    elif tier == "vision":
        if settings.vision_model.strip():
            ordered.append(settings.vision_model.strip())
    elif tier == "fast":
        if settings.fast_model.strip():
            ordered.append(settings.fast_model.strip())
    else:
        ordered.append(default_model_id())

    for spec in allowed_models():
        if spec.id not in ordered:
            ordered.append(spec.id)
    return ordered
