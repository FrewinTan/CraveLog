from decimal import Decimal
from uuid import UUID
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StrictBool

Text = Annotated[str, Field(max_length=500)]


class Dish(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=300)]
    price: Annotated[Decimal, Field(ge=0, le=1000000, decimal_places=2)] | None = None
    currency: Literal["SGD", "USD", "MYR", "EUR", "GBP", "AUD", "JPY"] | None = None
    evidence: Annotated[str, Field(max_length=20000)] = ""


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, Field(min_length=1, max_length=100)]
    restaurant: Text | None = None
    location: Text | None = None
    cuisine: Text | None = None
    dishes: Annotated[list[Dish], Field(max_length=50)] = Field(default_factory=list)
    evidence: dict[str, Annotated[str, Field(max_length=20000)]] = Field(
        default_factory=dict
    )


class SubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: Annotated[str, Field(min_length=1, max_length=2048)]
    retry: StrictBool = False
    retry_of: UUID | None = None


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidates: Annotated[list[Candidate], Field(min_length=1, max_length=30)]


class EditFoodRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate: Candidate


class FavoriteFoodRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    favorite: StrictBool
