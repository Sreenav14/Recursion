"""The one strict contract base (was copy-pasted into agents, campaigns
and the API with identical settings)."""

from pydantic import BaseModel, ConfigDict


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)
