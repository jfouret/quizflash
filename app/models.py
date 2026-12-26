from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Column, Text, UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel


def utc_now() -> datetime:
    """Return aware UTC for consistent storage and scheduler input."""
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; treat them as UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class User(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("oidc_issuer", "oidc_subject"),)

    id: int | None = Field(default=None, primary_key=True)
    email: str = Field(unique=True, index=True)
    display_name: str = ""
    password_hash: str | None = None
    role: str = "user"
    status: str = "pending"
    oidc_issuer: str | None = None
    oidc_subject: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    last_login_at: datetime | None = None


class AuthSession(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    token_hash: str = Field(unique=True, index=True)
    csrf_token: str
    user_agent: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    last_seen_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime


class ApiToken(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    name: str
    prefix: str
    token_hash: str = Field(unique=True, index=True)
    created_at: datetime = Field(default_factory=utc_now)
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class Deck(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    owner_id: int = Field(foreign_key="user.id", index=True)
    name: str
    description: str = ""
    context: str = ""
    scheduler: str = "fsrs"
    scheduler_params: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    grading_scale: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    eval_mode: str | None = None
    visibility: str = "private"
    source_deck_id: int | None = None
    created_at: datetime = Field(default_factory=utc_now)


class DeckFollow(SQLModel, table=True):
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    deck_id: int = Field(foreign_key="deck.id", primary_key=True)
    created_at: datetime = Field(default_factory=utc_now)


class Tag(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("owner_id", "name"),)

    id: int | None = Field(default=None, primary_key=True)
    owner_id: int = Field(foreign_key="user.id", index=True)
    name: str = Field(index=True)


class CardTag(SQLModel, table=True):
    card_id: int = Field(foreign_key="card.id", primary_key=True)
    tag_id: int = Field(foreign_key="tag.id", primary_key=True)


class Card(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    deck_id: int = Field(foreign_key="deck.id", index=True)
    question: str
    answer: str
    details: str = ""
    context: str = ""
    expected_time_s: int | None = None
    # [{"text": str, "correct": bool}]; empty for a free-text card.
    choices: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    show_count: bool = False
    shuffle: bool = False
    teacher_off: bool = False
    has_media: bool = False
    media_alt: str = ""
    # A card answered by a click: the image and its mask are in CardTarget.
    has_target: bool = False
    target_alt: str = ""
    # Classes of the right shapes, for an SVG; a raster has a mask instead.
    target_classes: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utc_now)
    tags: list[Tag] = Relationship(link_model=CardTag)

    @property
    def prompt_text(self) -> str:
        """The question as the judge and the teacher read it."""
        parts = [self.question]
        if self.has_media and self.media_alt:
            parts.append(f"Image on the card: {self.media_alt}")
        if self.has_target:
            image = f": {self.target_alt}" if self.target_alt else ""
            parts.append(f"The learner answers by clicking a place on an image{image}")
        if self.choices:
            parts.append("Choices:\n" + "\n".join(f"- {c['text']}" for c in self.choices))
        return "\n\n".join(parts)


class CardMedia(SQLModel, table=True):
    """Kept out of `card` so that listing a queue does not load every image."""

    card_id: int = Field(foreign_key="card.id", primary_key=True)
    data: str = Field(sa_column=Column(Text, nullable=False))


class CardTarget(SQLModel, table=True):
    """The response image of a click card, kept out of `card` like CardMedia."""

    card_id: int = Field(foreign_key="card.id", primary_key=True)
    data: str = Field(sa_column=Column(Text, nullable=False))
    # Black and white PNG, white where a click is right; empty for an SVG.
    mask: str = Field(default="", sa_column=Column(Text, nullable=False))


class CardState(SQLModel, table=True):
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    card_id: int = Field(foreign_key="card.id", primary_key=True)
    scheduler: str
    state: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    due: datetime = Field(index=True)
    last_review: datetime | None = None
    introduced_at: datetime


class AnswerLog(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    card_id: int = Field(foreign_key="card.id", index=True)
    mode: str
    input_method: str
    answer_text: str = ""
    response_time_ms: int
    stt_duration_ms: int | None = None
    audio_duration_ms: int | None = None
    rating: int
    is_correct: bool
    judge_feedback: str = ""
    judge_model: str = ""
    explanation: str = ""
    reviewed_at: datetime = Field(index=True)


class Settings(SQLModel, table=True):
    user_id: int = Field(foreign_key="user.id", primary_key=True)
    eval_mode: str = "ai_preselect"
    judge_language: str = "auto"
    stt_language: str = "auto"
    voice_auto_judge: bool = False
    auto_confirm: bool = False
    teacher_enabled: bool = True
    tts_enabled: bool = False
    question_vocal: bool = False
    teacher_vocal: bool = False
    batch_enabled: bool = True
    batch_size: int = 5
    auto_speak_questions: bool = False
    daily_new_limit: int = 0
    daily_review_limit: int = 0
    queue_mode: str = "priority"


class AppSettings(SQLModel, table=True):
    id: int = Field(default=1, primary_key=True)
    registration: str = "approval"
    allow_public_decks: bool = True
    teacher_allowed: bool = True
    voice_allowed: bool = True
    tts_allowed: bool = True
    default_settings: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class AgentConfig(SQLModel, table=True):
    """Admin-editable agent settings. API key values stay in the environment."""

    step: str = Field(primary_key=True)
    model: str = ""
    base_url: str = ""
    api_key_env: str = "OPENROUTER_API_KEY"
    voice: str = ""
    system_prompt: str = ""
    prompt_template: str = ""
    updated_at: datetime = Field(default_factory=utc_now)
