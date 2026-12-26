from collections.abc import Callable
from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AuthProvider
from fastmcp.server.dependencies import get_access_token
from sqlmodel import Session

from app import crud
from app.models import User
from app.schemas import (
    CardCreate,
    CardRead,
    CardUpdate,
    Choice,
    DeckCreate,
    DeckRead,
    DeckUpdate,
    DueCard,
    EvalMode,
    SchedulerName,
    StatsScope,
    TagRead,
)
from app.stats import get_stats as calculate_stats
from app.teacher.base import Teacher
from app.teacher.openrouter import OpenRouterTeacher
from app.teacher.service import explain_card as teacher_explanation


def create_mcp(
    session_factory: Callable[[], Session], teacher: Teacher, auth: AuthProvider | None
) -> FastMCP:
    mcp = FastMCP("QuizDeck", auth=auth)

    def current_user(session: Session) -> User:
        """Resolve the user bound to the verified bearer token of this request."""
        access = get_access_token()
        user = session.get(User, int(access.client_id)) if access else None
        if user is None or user.status != "active":
            raise ToolError("Authentication required")
        return user

    @mcp.tool
    def list_decks() -> list[dict[str, Any]]:
        """List all decks."""
        with session_factory() as session:
            return [
                DeckRead.model_validate(deck).model_dump(mode="json")
                for deck in crud.list_decks(session, current_user(session))
            ]

    @mcp.tool
    def get_deck(deck_id: int) -> dict[str, Any]:
        """Get one deck by numeric ID."""
        with session_factory() as session:
            return DeckRead.model_validate(
                crud.get_deck(session, current_user(session), deck_id)
            ).model_dump(mode="json")

    @mcp.tool
    def create_deck(
        name: str,
        description: str = "",
        context: str = "",
        scheduler: SchedulerName = "fsrs",
        scheduler_params: dict[str, Any] | None = None,
        eval_mode: EvalMode | None = None,
    ) -> dict[str, Any]:
        """Create a deck with optional context, scheduler, and evaluation settings."""
        data = DeckCreate(
            name=name,
            description=description,
            context=context,
            scheduler=scheduler,
            scheduler_params=scheduler_params or {},
            eval_mode=eval_mode,
        )
        with session_factory() as session:
            return DeckRead.model_validate(
                crud.create_deck(session, current_user(session), data)
            ).model_dump(mode="json")

    @mcp.tool
    def update_deck(deck_id: int, data: DeckUpdate) -> dict[str, Any]:
        """Patch a deck; omit fields to leave them unchanged."""
        with session_factory() as session:
            return DeckRead.model_validate(
                crud.update_deck(session, current_user(session), deck_id, data)
            ).model_dump(mode="json")

    @mcp.tool
    def delete_deck(deck_id: int) -> None:
        """Delete a deck, its cards, states, and answer logs."""
        with session_factory() as session:
            crud.delete_deck(session, current_user(session), deck_id)

    @mcp.tool
    def list_cards(deck_id: int | None = None, tag: str | None = None) -> list[dict[str, Any]]:
        """List cards, optionally filtered by deck ID or exact tag name."""
        with session_factory() as session:
            return [
                CardRead.model_validate(card).model_dump(mode="json")
                for card in crud.list_cards(session, current_user(session), deck_id, tag)
            ]

    @mcp.tool
    def get_card(card_id: int) -> dict[str, Any]:
        """Get one card by numeric ID.

        `has_media` and `has_target` tell whether it has a question image and a response
        image to click on. The images and the mask are not returned: keep your source file
        if you may have to edit them. `target_classes` lists the right classes of an SVG.
        """
        with session_factory() as session:
            return CardRead.model_validate(
                crud.get_card(session, current_user(session), card_id)
            ).model_dump(mode="json")

    @mcp.tool
    def create_card(
        deck_id: int,
        question: str,
        answer: str = "",
        details: str = "",
        context: str = "",
        expected_time_s: int | None = None,
        tags: list[str] | None = None,
        choices: list[Choice] | None = None,
        show_count: bool = False,
        shuffle: bool = False,
        teacher_off: bool = False,
        media: str = "",
        media_alt: str = "",
        target: str = "",
        target_mask: str = "",
        target_classes: list[str] | None = None,
        target_alt: str = "",
    ) -> dict[str, Any]:
        """Create a card and initialize its scheduling state.

        `choices` (2 to 9, at least one correct) makes a multiple-choice card: it is
        graded without the AI judge and `answer` is derived from the correct ones.
        `show_count` tells the learner how many to select; `shuffle` reorders them.
        `teacher_off` disables explanations for this card.
        `media` is one image shown with the question, as a data URI
        `data:image/(png|jpeg|gif|webp|svg+xml);base64,...` (up to 10 MB, SVG 1 MB).
        It is stored resized to 1600 px as WebP (SVG stays SVG), without metadata;
        `media_alt` describes it, for screen readers and for the judge and teacher.

        `target` makes a click card: a second image, separate from `media` and in the same
        formats, on which the learner clicks or taps ONE place. It is graded without the AI
        judge: in a right zone, or not. `answer` is still required and names the thing to
        find ("Femur"); `choices` are not allowed. The zones are hidden until the review.
        `target_alt` describes the image without giving the answer away. The right zone is:
        - for a PNG, JPEG, WebP or GIF, `target_mask`: a black and white image as a data
          URI (PNG is best) with the same proportions, white where a click is right, black
          elsewhere. Any size; both colours must be present.
        - for an SVG, `target_classes`: class names of the right shapes or `<g>` groups. A
          click on any of them is right, so for one structure give one class.
        Prefer an SVG when you draw the picture yourself. Example, "Click the right atrium":
        `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"><rect class="right-atrium"
        x="10" y="10" width="80" height="80" fill="#69c"/><rect class="left-atrium" x="110"
        y="10" width="80" height="80" fill="#c66"/></svg>` with
        `target_classes: ["right-atrium"]`.
        SVG rules: set a `viewBox`; give every shape worth naming a class, since the one
        clicked by mistake is kept in the history and told to the teacher; the topmost
        shape with a class wins, and unclassed shapes and text let the click through.
        Position shapes with plain attributes and `transform`: those placed or hidden by
        CSS, or drawn with `<use>`, cannot be clicked. Do not write the answer in the image.
        """
        data = CardCreate(
            deck_id=deck_id,
            question=question,
            answer=answer,
            details=details,
            context=context,
            expected_time_s=expected_time_s,
            tags=tags or [],
            choices=choices or [],
            show_count=show_count,
            shuffle=shuffle,
            teacher_off=teacher_off,
            media=media,
            media_alt=media_alt,
            target=target,
            target_mask=target_mask,
            target_classes=target_classes or [],
            target_alt=target_alt,
        )
        with session_factory() as session:
            return CardRead.model_validate(
                crud.create_card(session, current_user(session), data)
            ).model_dump(mode="json")

    @mcp.tool
    def update_card(card_id: int, data: CardUpdate) -> dict[str, Any]:
        """Patch a card; omit fields to leave them unchanged.

        `media` takes the same data URI as `create_card` ("" removes the image);
        `choices: []` turns the card back into free text and then needs `answer`.

        Click cards take the same `target*` fields as `create_card`:
        - fix a wrong zone: send only `target_mask` (raster) or `target_classes` (SVG); it
          replaces the previous one and applies to the stored image;
        - replace the image: send `target` with its own mask or classes, the previous ones
          are dropped;
        - `target: ""` removes the image and its zone: the card is free text again;
        - turn a multiple-choice card into a click card: send `choices: []` and `answer`
          together with the `target*` fields.
        """
        with session_factory() as session:
            return CardRead.model_validate(
                crud.update_card(session, current_user(session), card_id, data)
            ).model_dump(mode="json")

    @mcp.tool
    def delete_card(card_id: int) -> None:
        """Delete a card, its scheduling state, and answer logs."""
        with session_factory() as session:
            crud.delete_card(session, current_user(session), card_id)

    @mcp.tool
    def list_tags() -> list[dict[str, Any]]:
        """List all first-class tags."""
        with session_factory() as session:
            return [
                TagRead.model_validate(tag).model_dump(mode="json")
                for tag in crud.list_tags(session, current_user(session))
            ]

    @mcp.tool
    def list_due(deck_id: int | None = None) -> list[dict[str, Any]]:
        """List the current continuous review queue, ordered by due date."""
        with session_factory() as session:
            return [
                DueCard(
                    card=CardRead.model_validate(card),
                    due=state.due,
                    is_new=state.last_review is None,
                ).model_dump(mode="json")
                for card, state in crud.get_due(session, current_user(session), deck_id, mode="due")
            ]

    @mcp.tool
    def get_stats(scope: StatsScope, target: str) -> dict[str, Any]:
        """Aggregate answer logs for a deck/card ID or tag name."""
        with session_factory() as session:
            return calculate_stats(session, current_user(session), scope, target).model_dump(
                mode="json"
            )

    @mcp.tool
    def explain_card(card_id: int) -> dict[str, Any]:
        """Ask the LLM teacher to explain a card using its deck and card context."""
        with session_factory() as session:
            user = current_user(session)
            if not crud.get_app_settings(session).teacher_allowed:
                raise ToolError("Teacher explanations are disabled")
            resolved = teacher
            if isinstance(teacher, OpenRouterTeacher):
                resolved = OpenRouterTeacher.from_config(
                    crud.get_agent_config(session, "teacher"),
                    crud.get_agent_config(session, "verbalizer"),
                )
            explanation = teacher_explanation(session, user, card_id, resolved)
            return {"explanation": explanation, "model": resolved.model}

    @mcp.tool
    def list_public_decks() -> list[dict[str, Any]]:
        """List decks published in the public space by any user."""
        with session_factory() as session:
            current_user(session)
            return [
                {
                    **DeckRead.model_validate(deck).model_dump(mode="json"),
                    "owner_name": owner,
                    "card_count": count,
                }
                for deck, owner, count in crud.list_public_decks(session)
            ]

    @mcp.tool
    def follow_deck(deck_id: int) -> dict[str, Any]:
        """Follow a public deck to train on it without owning it."""
        with session_factory() as session:
            deck = crud.follow_deck(session, current_user(session), deck_id)
            return DeckRead.model_validate(deck).model_dump(mode="json")

    @mcp.tool
    def copy_deck(deck_id: int) -> dict[str, Any]:
        """Copy a public (or owned) deck into a new private deck you own."""
        with session_factory() as session:
            deck = crud.copy_deck(session, current_user(session), deck_id)
            return DeckRead.model_validate(deck).model_dump(mode="json")

    return mcp
