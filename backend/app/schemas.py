from datetime import datetime

from pydantic import BaseModel, Field


class IngestRequest(BaseModel):
    url: str = Field(..., min_length=8, description="YouTube channel or video URL")
    max_episodes: int | None = Field(default=None, ge=1, le=50)


class EpisodeOut(BaseModel):
    id: int
    channel_id: int
    video_id: str
    title: str
    url: str
    published_at: datetime | None
    duration_s: float | None
    transcript_source: str | None
    status: str
    error_message: str | None

    model_config = {"from_attributes": True}

    @classmethod
    def model_validate(cls, obj, *args, **kwargs):  # type: ignore[override]
        data = {
            "id": obj.id,
            "channel_id": obj.channel_id,
            "video_id": obj.video_id,
            "title": obj.title,
            "url": obj.url,
            "published_at": obj.published_at,
            "duration_s": obj.duration_s,
            "transcript_source": getattr(obj.transcript_source, "value", obj.transcript_source),
            "status": getattr(obj.status, "value", obj.status),
            "error_message": obj.error_message,
        }
        return super().model_validate(data, *args, **kwargs)


class ChannelOut(BaseModel):
    id: int
    url: str
    name: str
    platform: str
    created_at: datetime
    episode_count: int = 0
    ready_count: int = 0

    model_config = {"from_attributes": True}


class IngestResponse(BaseModel):
    channel: ChannelOut
    episodes: list[EpisodeOut]
    message: str


class ChatMessage(BaseModel):
    role: str = Field(..., pattern="^(user|assistant)$")
    content: str = Field(..., min_length=1)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3)
    channel_id: int | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)
    history: list[ChatMessage] = Field(default_factory=list)


class SourceChunk(BaseModel):
    episode_id: int
    episode_title: str
    url: str
    start_s: float
    end_s: float
    text: str
    score: float


class AskResponse(BaseModel):
    answer: str
    sources: list[SourceChunk]


class HealthResponse(BaseModel):
    status: str
    openai_configured: bool
    google_oauth_configured: bool = False


class AuthMeResponse(BaseModel):
    signed_in: bool
    email: str | None = None
    name: str | None = None
    picture: str | None = None
    google_oauth_configured: bool = False
