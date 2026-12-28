from datetime import datetime
from typing import Annotated, List, Optional

from pydantic import VERSION, BaseModel, ConfigDict, Field, ValidationError

if not hasattr(BaseModel, 'model_validate'):
    raise ImportError('pydantic v2 is required for TestPydantic2')


class TestPydantic2:
    package = 'pydantic2'
    version = str(VERSION)

    def __init__(self, allow_extra):
        class Location(BaseModel):
            latitude: Optional[float] = None
            longitude: Optional[float] = None

        class Skill(BaseModel):
            subject: str
            subject_id: int
            category: str
            qual_level: str
            qual_level_id: int
            qual_level_ranking: float = 0

        class Model(BaseModel):
            model_config = ConfigDict(extra='allow' if allow_extra else 'forbid')
            id: int
            client_name: Annotated[str, Field(max_length=255)]
            sort_index: float
            client_phone: Optional[Annotated[str, Field(max_length=255)]] = None
            location: Optional[Location] = None
            contractor: Optional[Annotated[int, Field(gt=0)]] = None
            upstream_http_referrer: Optional[Annotated[str, Field(max_length=1023)]] = None
            grecaptcha_response: Annotated[str, Field(min_length=20, max_length=1000)]
            last_updated: Optional[datetime] = None
            skills: List[Skill] = []

        self.model = Model

    def validate(self, data):
        try:
            return True, self.model.model_validate(data)
        except ValidationError as e:
            return False, e.errors()

    def to_json(self, model):
        return model.model_dump_json()
