from fastapi import APIRouter, Response, status

from app import crud
from app.dependencies import CurrentUser, SessionDep
from app.media import decode, zones
from app.schemas import CardCreate, CardRead, CardUpdate

router = APIRouter(prefix="/api/cards", tags=["cards"])


@router.get("", response_model=list[CardRead])
def list_cards(
    session: SessionDep, user: CurrentUser, deck_id: int | None = None, tag: str | None = None
) -> list[CardRead]:
    return [CardRead.model_validate(card) for card in crud.list_cards(session, user, deck_id, tag)]


@router.post("", response_model=CardRead, status_code=status.HTTP_201_CREATED)
def create_card(data: CardCreate, session: SessionDep, user: CurrentUser) -> CardRead:
    return CardRead.model_validate(crud.create_card(session, user, data))


@router.get("/{card_id}", response_model=CardRead)
def get_card(card_id: int, session: SessionDep, user: CurrentUser) -> CardRead:
    return CardRead.model_validate(crud.get_card(session, user, card_id))


@router.get("/{card_id}/media")
def card_media(card_id: int, session: SessionDep, user: CurrentUser) -> Response:
    return _image(*decode(crud.get_card_media(session, user, card_id)))


@router.get("/{card_id}/target")
def card_target(card_id: int, session: SessionDep, user: CurrentUser) -> Response:
    return _image(*decode(crud.get_card_target(session, user, card_id)[0]))


@router.get("/{card_id}/target/zones")
def card_target_zones(card_id: int, session: SessionDep, user: CurrentUser) -> Response:
    """The mask of a raster response image, or the bare shapes of an SVG one."""
    return _image(*zones(*crud.get_card_target(session, user, card_id)))


def _image(mime: str, data: bytes) -> Response:
    # An SVG opened as a page is a document: sandbox it so nothing in it can run.
    policy = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    return Response(data, media_type=mime, headers={"Content-Security-Policy": policy})


@router.patch("/{card_id}", response_model=CardRead)
def update_card(card_id: int, data: CardUpdate, session: SessionDep, user: CurrentUser) -> CardRead:
    return CardRead.model_validate(crud.update_card(session, user, card_id, data))


@router.delete("/{card_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_card(card_id: int, session: SessionDep, user: CurrentUser) -> Response:
    crud.delete_card(session, user, card_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
