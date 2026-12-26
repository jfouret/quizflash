from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.grading import DEFAULT_LABELS, DEFAULT_MAX, MAX_MAX
from app.media import MAX_INPUT_CHARS, clean, clean_mask, clean_target

# Bounds on free text: the database is user-writable and LLM calls are billed per token.
MAX_TEXT = 10_000
MAX_ANSWER = 20_000
MAX_TAG = 50
MAX_TAGS = 50
MAX_CHOICE = 500
MAX_CHOICES = 9  # one per digit key
MAX_CLASSES = 50
TAG = Annotated[str, Field(min_length=1, max_length=MAX_TAG)]
SvgClass = Annotated[str, Field(pattern=r"^\S+$", max_length=200)]

EvalMode = Literal["ai_preselect", "ai_assess"]
SchedulerName = Literal["fsrs", "sm2"]
InputMethod = Literal["text", "voice"]
StatsScope = Literal["deck", "card", "tag"]
Visibility = Literal["private", "public"]
Registration = Literal["open", "approval", "closed"]
UserStatus = Literal["pending", "active", "disabled"]
Role = Literal["admin", "user"]


class TagRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class GradingScale(BaseModel):
    """Levels run from 0 to `max`; labels are optional and may be sparse."""

    max: int = Field(default=DEFAULT_MAX, ge=1, le=MAX_MAX)
    labels: dict[int, str] = Field(default_factory=dict)

    @field_validator("labels")
    @classmethod
    def _check_labels(cls, labels: dict[int, str], info: Any) -> dict[int, str]:
        maximum = info.data.get("max", DEFAULT_MAX)
        clean: dict[int, str] = {}
        for level, text in labels.items():
            if not 0 <= level <= maximum:
                raise ValueError(f"label level {level} is outside 0..{maximum}")
            text = text.strip()
            if not 1 <= len(text) <= 40:
                raise ValueError("labels must be 1 to 40 characters")
            clean[level] = text
        return clean


class DeckCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=MAX_TEXT)
    context: str = Field(default="", max_length=MAX_TEXT)
    scheduler: SchedulerName = "fsrs"
    scheduler_params: dict[str, Any] = Field(default_factory=dict)
    grading_scale: GradingScale = Field(
        default_factory=lambda: GradingScale(max=DEFAULT_MAX, labels=dict(DEFAULT_LABELS))
    )
    eval_mode: EvalMode | None = None
    visibility: Visibility = "private"


class DeckUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=MAX_TEXT)
    context: str | None = Field(default=None, max_length=MAX_TEXT)
    scheduler: SchedulerName | None = None
    scheduler_params: dict[str, Any] | None = None
    grading_scale: GradingScale | None = None
    eval_mode: EvalMode | None = None
    visibility: Visibility | None = None


class DeckRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    context: str
    scheduler: str
    scheduler_params: dict[str, Any]
    grading_scale: dict[str, Any]
    eval_mode: str | None
    owner_id: int
    visibility: str
    source_deck_id: int | None
    created_at: datetime


class PublicDeckRead(DeckRead):
    owner_name: str
    card_count: int
    following: bool


class Choice(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_CHOICE)
    correct: bool = False

    @field_validator("text")
    @classmethod
    def _one_line(cls, text: str) -> str:
        text = " ".join(text.split())
        if not text:
            raise ValueError("choices cannot be empty")
        return text


def _check_choices(choices: list[Choice] | None) -> list[Choice] | None:
    if not choices:
        return choices
    if len(choices) < 2:
        raise ValueError("a multiple-choice card needs at least 2 choices")
    if len({choice.text.casefold() for choice in choices}) != len(choices):
        raise ValueError("choices must be different from each other")
    if not any(choice.correct for choice in choices):
        raise ValueError("at least one choice must be correct")
    return choices


def _check_media(media: str | None) -> str | None:
    # What the validator returns is what gets stored.
    return clean(media) if media else media


def _check_target(target: str | None) -> str | None:
    return clean_target(target) if target else target


def _check_mask(mask: str | None) -> str | None:
    return clean_mask(mask) if mask else mask


class CardCreate(BaseModel):
    deck_id: int
    question: str = Field(min_length=1, max_length=MAX_TEXT)
    # Required for a free-text card, derived from the correct choices otherwise.
    answer: str = Field(default="", max_length=MAX_TEXT)
    details: str = Field(default="", max_length=MAX_TEXT)
    context: str = Field(default="", max_length=MAX_TEXT)
    expected_time_s: int | None = Field(default=None, ge=1)
    tags: list[TAG] = Field(default_factory=list, max_length=MAX_TAGS)
    choices: list[Choice] = Field(default_factory=list, max_length=MAX_CHOICES)
    show_count: bool = False
    shuffle: bool = False
    teacher_off: bool = False
    media: str = Field(default="", max_length=MAX_INPUT_CHARS)
    media_alt: str = Field(default="", max_length=MAX_TEXT)
    # A response image to click on. Its right zone is a mask (raster) or classes (SVG).
    target: str = Field(default="", max_length=MAX_INPUT_CHARS)
    target_mask: str = Field(default="", max_length=MAX_INPUT_CHARS)
    target_classes: list[SvgClass] = Field(default_factory=list, max_length=MAX_CLASSES)
    target_alt: str = Field(default="", max_length=MAX_TEXT)

    _choices = field_validator("choices")(_check_choices)
    _media = field_validator("media")(_check_media)
    _target = field_validator("target")(_check_target)
    _mask = field_validator("target_mask")(_check_mask)

    @model_validator(mode="after")
    def _fill_answer(self) -> "CardCreate":
        if self.choices:
            self.answer = "\n".join(c.text for c in self.choices if c.correct)
        elif not self.answer:
            raise ValueError("answer is required")
        return self


class CardUpdate(BaseModel):
    deck_id: int | None = None
    question: str | None = Field(default=None, min_length=1, max_length=MAX_TEXT)
    answer: str | None = Field(default=None, min_length=1, max_length=MAX_TEXT)
    details: str | None = Field(default=None, max_length=MAX_TEXT)
    context: str | None = Field(default=None, max_length=MAX_TEXT)
    expected_time_s: int | None = Field(default=None, ge=1)
    tags: list[TAG] | None = Field(default=None, max_length=MAX_TAGS)
    # [] turns the card back into free text, which then needs an `answer`.
    choices: list[Choice] | None = Field(default=None, max_length=MAX_CHOICES)
    show_count: bool | None = None
    shuffle: bool | None = None
    teacher_off: bool | None = None
    # "" removes the image.
    media: str | None = Field(default=None, max_length=MAX_INPUT_CHARS)
    media_alt: str | None = Field(default=None, max_length=MAX_TEXT)
    # "" removes the response image. A new one drops the stored mask and classes; a mask
    # or classes sent alone apply to the stored image.
    target: str | None = Field(default=None, max_length=MAX_INPUT_CHARS)
    target_mask: str | None = Field(default=None, max_length=MAX_INPUT_CHARS)
    target_classes: list[SvgClass] | None = Field(default=None, max_length=MAX_CLASSES)
    target_alt: str | None = Field(default=None, max_length=MAX_TEXT)

    _choices = field_validator("choices")(_check_choices)
    _media = field_validator("media")(_check_media)
    _target = field_validator("target")(_check_target)
    _mask = field_validator("target_mask")(_check_mask)


class CardRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    deck_id: int
    question: str
    answer: str
    details: str
    context: str
    expected_time_s: int | None
    created_at: datetime
    tags: list[TagRead]
    choices: list[Choice]
    show_count: bool
    shuffle: bool
    teacher_off: bool
    # The image itself is served by GET /api/cards/{id}/media.
    has_media: bool
    media_alt: str
    # The response image and its zones: GET /api/cards/{id}/target and /target/zones.
    has_target: bool
    target_alt: str
    target_classes: list[str]


class DueCard(BaseModel):
    card: CardRead
    due: datetime
    is_new: bool
    grading_scale: dict[str, Any] = Field(default_factory=dict)


class SettingsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    eval_mode: str
    judge_language: str
    stt_language: str
    voice_auto_judge: bool
    auto_confirm: bool
    teacher_enabled: bool
    tts_enabled: bool
    question_vocal: bool
    teacher_vocal: bool
    batch_enabled: bool
    batch_size: int
    auto_speak_questions: bool
    daily_new_limit: int
    daily_review_limit: int
    queue_mode: Literal["priority", "due"]


class SettingsUpdate(BaseModel):
    eval_mode: EvalMode | None = None
    judge_language: str | None = Field(default=None, min_length=1, max_length=35)
    stt_language: str | None = Field(default=None, min_length=1, max_length=35)
    voice_auto_judge: bool | None = None
    auto_confirm: bool | None = None
    teacher_enabled: bool | None = None
    tts_enabled: bool | None = None
    question_vocal: bool | None = None
    teacher_vocal: bool | None = None
    batch_enabled: bool | None = None
    batch_size: int | None = Field(default=None, ge=1, le=50)
    auto_speak_questions: bool | None = None
    daily_new_limit: int | None = Field(default=None, ge=0)
    daily_review_limit: int | None = Field(default=None, ge=0)
    queue_mode: Literal["priority", "due"] | None = None


class TranscribeResponse(BaseModel):
    text: str
    stt_duration_ms: int
    audio_duration_ms: int


class Click(BaseModel):
    """Where the learner clicked, in fractions of the image's width and height."""

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    # SVG only: classes of the shape under the click and of the groups around it.
    classes: list[SvgClass] = Field(default_factory=list, max_length=MAX_CLASSES)


class AnswerRequest(BaseModel):
    card_id: int
    answer_text: str = Field(default="", max_length=MAX_ANSWER)
    input_method: InputMethod
    response_time_ms: int = Field(ge=0)
    stt_duration_ms: int | None = Field(default=None, ge=0)
    audio_duration_ms: int | None = Field(default=None, ge=0)
    preview: bool = False
    confirmed: bool = False
    self_fallback: bool = False
    fallback_token: str | None = None
    rating: int | None = Field(default=None, ge=0, le=MAX_MAX)
    is_correct: bool | None = None
    # Multiple-choice cards: indices into the card's choices, in written order.
    selected: list[int] = Field(default_factory=list, max_length=MAX_CHOICES)
    click: Click | None = None
    judge_feedback: str = Field(default="", max_length=MAX_TEXT)
    judge_model: str = Field(default="", max_length=200)


class ExplainRequest(BaseModel):
    card_id: int
    log_id: int | None = None


class SpeakQuestionRequest(ExplainRequest):
    # The order the choices are shown in, when they are shuffled.
    order: list[int] | None = Field(default=None, max_length=MAX_CHOICES)


class SpeakTextRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_ANSWER)
    vocal: bool = False


class ExplainResponse(BaseModel):
    explanation: str
    model: str


class AnswerResponse(BaseModel):
    status: Literal["pending", "reviewed", "fallback_required"]
    mode: str
    rating: int | None = None
    is_correct: bool | None = None
    feedback: str = ""
    judge_model: str = ""
    fallback_token: str | None = None
    due: datetime | None = None
    log_id: int | None = None


class StatsResponse(BaseModel):
    total: int
    correct: int
    incorrect: int
    correct_rate: float
    avg_response_time_ms: float | None
    by_mode: dict[str, int]


class StatsBreakdownItem(BaseModel):
    key: str
    label: str
    total: int
    correct: int
    correct_rate: float
    avg_rating: float | None
    avg_normalized: float | None


class StatsBreakdownResponse(BaseModel):
    group: Literal["card", "tag"]
    items: list[StatsBreakdownItem]


class HistoryItem(BaseModel):
    id: int
    card_id: int
    deck_id: int
    deck_name: str
    question: str
    has_media: bool
    media_alt: str
    has_target: bool
    target_alt: str
    answer: str
    answer_text: str
    input_method: str
    mode: str
    rating: int
    max_level: int
    rating_label: str
    is_correct: bool
    judge_feedback: str
    judge_model: str
    explanation: str
    response_time_ms: int
    reviewed_at: datetime


class HistoryPage(BaseModel):
    total: int
    items: list[HistoryItem]


class HistoryCleared(BaseModel):
    deleted: int


class AppSettingsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    registration: str
    allow_public_decks: bool
    teacher_allowed: bool
    voice_allowed: bool
    tts_allowed: bool
    default_settings: dict[str, Any]


class AppSettingsUpdate(BaseModel):
    registration: Registration | None = None
    allow_public_decks: bool | None = None
    teacher_allowed: bool | None = None
    voice_allowed: bool | None = None
    tts_allowed: bool | None = None
    default_settings: SettingsUpdate | None = None


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str
    role: str
    status: str
    oidc_subject: str | None
    created_at: datetime
    last_login_at: datetime | None


class UserAdminUpdate(BaseModel):
    status: UserStatus | None = None
    role: Role | None = None


class MeResponse(BaseModel):
    user: UserRead
    csrf_token: str


class ApiTokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ApiTokenRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    prefix: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiTokenCreated(ApiTokenRead):
    token: str


API_KEY_ENV = Annotated[
    str, Field(min_length=1, max_length=100, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
]


class AgentConfigUpdate(BaseModel):
    model: str | None = Field(default=None, max_length=200)
    base_url: str | None = Field(default=None, max_length=500)
    api_key_env: API_KEY_ENV | None = None
    voice: str | None = Field(default=None, max_length=100)
    system_prompt: str | None = Field(default=None, max_length=MAX_ANSWER)
    prompt_template: str | None = Field(default=None, max_length=MAX_ANSWER)
