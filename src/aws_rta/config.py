from pathlib import Path

import yaml
from pydantic import BaseModel, Field, TypeAdapter


class Rates(BaseModel):
    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_read: float | None = Field(default=None, ge=0)
    cache_write: float | None = Field(default=None, ge=0)


class ModelConfig(BaseModel):
    name: str
    model_id: str
    region: str
    max_tokens: int = Field(default=4096, gt=0)
    parameters: dict = Field(default_factory=dict)
    rates: Rates
    long_context_rates: Rates | None = None
    long_context_threshold: int | None = Field(default=None, gt=0)
    pricing_source: str
    pricing_date: str
    inference: str = "Global Standard"


def load_models(path: Path):
    return TypeAdapter(dict[str, ModelConfig]).validate_python(
        yaml.safe_load(path.read_text(encoding="utf-8"))
    )
