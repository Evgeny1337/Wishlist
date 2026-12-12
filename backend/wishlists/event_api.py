from http import HTTPStatus
from typing import List

from django.db.models import Q
from django.http import HttpRequest
from django.shortcuts import get_object_or_404
from ninja import Router, Status, Query
from ninja.errors import HttpError
from pydantic import PositiveInt

from invites.auth import TelegramJWTAuth
from wishlists.access import (
    can_view_event_wishlist,
    can_view_own_event,
    can_view_someone_else_event,
)
from wishlists.models import WishList, Event
from wishlists.schemas import (
    DeletedResponse,
    DetailSchema,
    EventCreateRequest,
    EventResponse,
    EventUpdateRequest,
    ValidationErrorSchema,
)
from wishlists.schemas.event import EventTypesFilter

events_router = Router(auth=TelegramJWTAuth())

_UNPROCESSABLE = DetailSchema | ValidationErrorSchema

_EVENT_TYPE_FILTERS = {
    EventTypesFilter.ALL: can_view_event_wishlist,
    EventTypesFilter.MINE: can_view_own_event,
    EventTypesFilter.SOMEONE: can_view_someone_else_event,
}


@events_router.post(
    "/",
    response={
        HTTPStatus.CREATED: EventResponse,
        HTTPStatus.NOT_FOUND: DetailSchema,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
    },
)
def create_event(request: HttpRequest, payload: EventCreateRequest):
    owner = request.auth
    wishlist = None
    if payload.wishlist is not None:
        wishlist = get_object_or_404(WishList, pk=payload.wishlist, owner=owner)
    event = Event.objects.create(
        title=payload.title,
        owner=owner,
        wishlist=wishlist,
        starts_at=payload.starts_at,
    )
    return Status(HTTPStatus.CREATED, event)


@events_router.get(
    "/",
    response={
        HTTPStatus.OK: List[EventResponse],
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
    },
)
def list_events(
    request: HttpRequest,
    eventType: Query[EventTypesFilter | None] = None,
):
    profile = request.auth
    access_filter = _EVENT_TYPE_FILTERS[eventType or EventTypesFilter.ALL]
    events = (
        Event.objects.filter(access_filter(profile))
        .order_by("starts_at")
        .distinct()
    )
    return Status(HTTPStatus.OK, list(events))


@events_router.get(
    "/{event_id}/",
    response={
        HTTPStatus.OK: EventResponse,
        HTTPStatus.NOT_FOUND: DetailSchema,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
    },
)
def get_event(request: HttpRequest, event_id: PositiveInt):
    profile = request.auth
    event = Event.objects.filter(Q(pk=event_id) & can_view_event_wishlist(profile=profile)).first()
    if not event:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такого события нет, либо у вас нет прав")
    return Status(HTTPStatus.OK, event)


@events_router.patch(
    "/{event_id}/",
    response={
        HTTPStatus.OK: EventResponse,
        HTTPStatus.NOT_FOUND: DetailSchema,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
    },
)
def update_event(request: HttpRequest, event_id: PositiveInt, payload: EventUpdateRequest):
    owner = request.auth
    event = get_object_or_404(Event, pk=event_id, owner=owner)
    updates = payload.model_dump(exclude_unset=True)
    if "wishlist" in updates:
        wishlist_id = updates["wishlist"]
        updates["wishlist"] = (
            None
            if wishlist_id is None
            else get_object_or_404(WishList, pk=wishlist_id, owner=owner)
        )
    if updates:
        for attr, value in updates.items():
            setattr(event, attr, value)
        event.save(update_fields=list(updates))
    return Status(HTTPStatus.OK, event)


@events_router.delete(
    "/{event_id}/",
    response={
        HTTPStatus.OK: DeletedResponse,
        HTTPStatus.NOT_FOUND: DetailSchema,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
    },
)
def delete_event(request: HttpRequest, event_id: PositiveInt):
    owner = request.auth
    event = get_object_or_404(Event, pk=event_id, owner=owner)
    deleted_count, details = event.delete()
    return Status(
        HTTPStatus.OK,
        DeletedResponse(deleted_count=deleted_count, details=details),
    )

