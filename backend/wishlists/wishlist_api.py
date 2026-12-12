from http import HTTPStatus
from typing import List

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError, Q
from django.shortcuts import get_object_or_404
from ninja.errors import HttpError
from pydantic import PositiveInt
from django.http import HttpRequest
from ninja import Router, Status, Path, Query


from invites.auth import TelegramJWTAuth
from .access import can_view_wishlist, can_edit_wishlist, can_view_someone_else_wishlist
from invites.models import TelegramProfile
from .link_preview import fetch_link_preview
from .models import WishList, Wish, WishReservation, WishListAccess, Event
from .schemas import (
    DeletedResponse,
    DetailSchema,
    ProfileResponse,
    ValidationErrorSchema,
    WishCreateRequest,
    WishListAccessDeleteResponse,
    WishListAccessRequest,
    WishListAccessResponse,
    WishListCreateRequest,
    WishListQueryParams,
    WishListResponse,
    WishListUpdateRequest,
    WishPath,
    WishReservationResponse,
    WishReserveDeleteResponse,
    WishResponse,
    WishUpdateRequest, EventResponse,
)

wishlists_router = Router(auth=TelegramJWTAuth())


_UNPROCESSABLE = DetailSchema | ValidationErrorSchema


@wishlists_router.post(
    "/",
    response={
        HTTPStatus.CREATED: WishListResponse,
        HTTPStatus.BAD_REQUEST: DetailSchema,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
        HTTPStatus.NOT_FOUND: DetailSchema,
    },
)
def create_wishlist(request: HttpRequest, data: WishListCreateRequest):
    profile = request.auth
    wishlist = WishList.objects.create(
        owner=profile,
        title=data.title,
        is_anonymous=data.is_anonymous,
    )
    return Status(HTTPStatus.CREATED, wishlist)


@wishlists_router.get(
    "/",
    response={
        HTTPStatus.OK: List[WishListResponse],
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
        HTTPStatus.NOT_FOUND: DetailSchema,
    },
)
def get_wishlists(request: HttpRequest):
    profile = request.auth
    wishlists = (WishList.objects.
                 prefetch_related('events').
                 filter(owner=profile))
    return Status(HTTPStatus.OK, wishlists)


@wishlists_router.get(
    "/{wishlist_id}/",
    response={
        HTTPStatus.OK: WishListResponse,
        HTTPStatus.NOT_FOUND: DetailSchema,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
    },
)
def get_wishlist(
    request: HttpRequest,
    wishlist_id: PositiveInt,
):
    profile = request.auth
    wishlist = (
        WishList.objects.prefetch_related("events")
        .filter(Q(id=wishlist_id) & can_view_wishlist(profile))
        .first()
    )
    if wishlist is None:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такой wishlist не существует или у вас нет прав для просмотра")
    return Status(HTTPStatus.OK, wishlist)


@wishlists_router.patch(
    "/{wishlist_id}/",
    response={
        HTTPStatus.OK: WishListResponse,
        HTTPStatus.NOT_FOUND: DetailSchema,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
    },
)
def update_wishlist(
    request: HttpRequest,
    wishlist_id: PositiveInt,
    data: WishListUpdateRequest,
):
    profile = request.auth
    wishlist = WishList.objects.filter(owner=profile, id=wishlist_id).first()
    if wishlist is None:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такого вишлиста нету")
    updates = data.model_dump(exclude_unset=True)
    if updates:
        for attr, value in updates.items():
            setattr(wishlist, attr, value)
        wishlist.save(update_fields=list(updates))
    wishlist = WishList.objects.prefetch_related("events").get(pk=wishlist.pk)
    return Status(HTTPStatus.OK, wishlist)


@wishlists_router.delete(
    "/{wishlist_id}/",
    response={
        HTTPStatus.OK: DeletedResponse,
        HTTPStatus.NOT_FOUND: DetailSchema,
        HTTPStatus.CONFLICT: DetailSchema,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
    },
)
def delete_wishlist(
    request: HttpRequest,
    wishlist_id: PositiveInt,
):
    profile = request.auth
    wishlist = (WishList.objects.
                prefetch_related("events").
                filter(owner=profile, id=wishlist_id).first())
    if wishlist is None:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такого вишлиста нету")
    try:
        wishlist.events.update(wishlist=None)
        deleted_count, details = wishlist.delete()
    except ProtectedError:
        raise HttpError(
            HTTPStatus.CONFLICT,
            "Нельзя удалить вишлист, пока к нему привязаны события",
        )
    return DeletedResponse(details=details, deleted_count=deleted_count)


@wishlists_router.post(
    "/{wishlist_id}/wishes/",
    response={
        HTTPStatus.CREATED: WishResponse,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
        HTTPStatus.NOT_FOUND: DetailSchema,
    },
)
def create_wish(request: HttpRequest, wishlist_id: PositiveInt, data: WishCreateRequest):
    profile = request.auth
    wishlist = get_object_or_404(WishList, owner=profile, id=wishlist_id)
    preview_data = fetch_link_preview(str(data.url)) if data.url else None
    wish = Wish.objects.create(
        wishlist=wishlist,
        title=data.title,
        note=data.note,
        url=str(data.url) if data.url else "",
        priority=data.priority,
        preview_title = preview_data['preview_title'] if preview_data else "",
        preview_image_url = preview_data['preview_image_url'] if preview_data else "",
    )
    return Status(HTTPStatus.CREATED, wish)


@wishlists_router.get(
    "/{wishlist_id}/wishes/{wish_id}/",
    response={
        HTTPStatus.OK: WishResponse,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
        HTTPStatus.NOT_FOUND: DetailSchema,
    }
)
def get_wish(
        request: HttpRequest,
        path: Path[WishPath],
):
    profile = request.auth
    wishlist = WishList.objects.filter(Q(id=path.wishlist_id) & can_view_wishlist(profile)).first()
    if wishlist is None:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такой wishlist не существует или у вас нет прав для просмотра")
    wish = get_object_or_404(Wish.objects.prefetch_related('reservation'), wishlist=wishlist, id=path.wish_id)
    return Status(HTTPStatus.OK, wish)


@wishlists_router.get(
    "/{wishlist_id}/wishes/",
    response={
        HTTPStatus.OK: List[WishResponse],
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
        HTTPStatus.NOT_FOUND: DetailSchema,
    },
)
def get_wishes(
    request: HttpRequest,
    wishlist_id: PositiveInt,
    filters: Query[WishListQueryParams]
):
    profile = request.auth
    wishlist = WishList.objects.filter(Q(id=wishlist_id) & can_view_wishlist(profile)).first()
    if wishlist is None:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такой wishlist не существует или у вас нет прав для просмотра")
    wishes = Wish.objects.prefetch_related('reservation').filter(wishlist=wishlist).order_by("-priority", "-created_at")
    wishes = filters.filter(wishes)
    return Status(HTTPStatus.OK, wishes)


@wishlists_router.delete(
    "/{wishlist_id}/wishes/{wish_id}/",
    response={
        HTTPStatus.OK: DeletedResponse,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
        HTTPStatus.NOT_FOUND: DetailSchema,
    },
)
def delete_wish(
        request: HttpRequest,
        path: Path[WishPath],
):
    profile = request.auth
    wishlist = get_object_or_404(WishList, owner=profile, id=path.wishlist_id)
    deleted_count, details = Wish.objects.filter(wishlist=wishlist, id=path.wish_id).delete()
    if deleted_count == 0:
        raise HttpError(HTTPStatus.NOT_FOUND, "Нет такого wish")
    return DeletedResponse(details=details, deleted_count=deleted_count)


@wishlists_router.patch(
    "/{wishlist_id}/wishes/{wish_id}/",
    response={
        HTTPStatus.OK: WishResponse,
        HTTPStatus.UNPROCESSABLE_ENTITY: _UNPROCESSABLE,
        HTTPStatus.NOT_FOUND: DetailSchema,
    }
)
def update_wish(
        request: HttpRequest,
        path: Path[WishPath],
        body: WishUpdateRequest,
):
    profile = request.auth
    wishlist = get_object_or_404(WishList, owner=profile, id=path.wishlist_id)
    wish = get_object_or_404(Wish.objects.prefetch_related('reservation'), id=path.wish_id, wishlist=wishlist)
    updates = body.model_dump(exclude_unset=True)
    if 'url' in updates:
        updates["url"] = str(updates["url"]) if updates["url"] else ""
        if updates["url"]:
            preview = fetch_link_preview(updates["url"])
            updates["preview_title"] = preview["preview_title"]
            updates["preview_image_url"] = preview["preview_image_url"]
        else:
            updates["preview_title"] = ""
            updates["preview_image_url"] = ""
    with transaction.atomic():
        if updates:
            wish.reservation.all().delete()
            for attr, value in updates.items():
                setattr(wish, attr, value)
            wish.save(update_fields=list(updates))
    return Status(HTTPStatus.OK, wish)


@wishlists_router.post(
    "/{wishlist_id}/wishes/{wish_id}/reserve/",
    response={
        HTTPStatus.CREATED: WishReservationResponse,
        HTTPStatus.NOT_FOUND: DetailSchema,
        HTTPStatus.BAD_REQUEST: DetailSchema,
        HTTPStatus.CONFLICT: DetailSchema,
    }
)
def reserve_wish(
        request: HttpRequest,
        path: Path[WishPath],
):
    profile = request.auth
    wishlist = WishList.objects.filter(Q(id=path.wishlist_id) & can_view_wishlist(profile)).first()
    if wishlist is None:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такой wishlist не существует или у вас нет прав для просмотра")
    wish = get_object_or_404(Wish, pk=path.wish_id, wishlist_id=path.wishlist_id)
    if profile == wishlist.owner:
        raise HttpError(HTTPStatus.BAD_REQUEST, "Владелец вишлиста не может бронировать свои желания")
    try:
        WishReservation.objects.create(
            wish=wish,
            profile=profile,
        )
    except IntegrityError as exc:
        raise HttpError(
            HTTPStatus.CONFLICT,
            "Желание уже забронировано",
        ) from exc
    return Status(HTTPStatus.CREATED, WishReservationResponse(
        wish=wish.id,
        is_reserved=True,
    ))


@wishlists_router.get(
    "/{wishlist_id}/wishes/{wish_id}/reserve/",
    response={
        HTTPStatus.OK: WishReservationResponse,
        HTTPStatus.NOT_FOUND: DetailSchema,
    }
)
def get_reserve_wish(
        request: HttpRequest,
        path: Path[WishPath],
):
    profile = request.auth
    wishlist = WishList.objects.filter(Q(id=path.wishlist_id) & can_view_wishlist(profile)).first()
    if wishlist is None:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такой wishlist не существует или у вас нет прав для просмотра")
    wish = get_object_or_404(Wish, pk=path.wish_id, wishlist_id=path.wishlist_id)
    try:
        WishReservation.objects.get(wish=wish, profile=profile)
    except WishReservation.DoesNotExist:
        return Status(HTTPStatus.OK, WishReservationResponse(
            wish=wish.id,
            is_reserved=False,
        ))
    return Status(HTTPStatus.OK, WishReservationResponse(
        wish=wish.id,
        is_reserved=True
    ))


@wishlists_router.delete(
    "/{wishlist_id}/wishes/{wish_id}/reserve/",
    response={
        HTTPStatus.OK: WishReserveDeleteResponse,
        HTTPStatus.NOT_FOUND: DetailSchema,
    }
)
def delete_reserve_wish(
        request: HttpRequest,
        path: Path[WishPath],
):
    profile = request.auth
    wishlist = WishList.objects.filter(Q(id=path.wishlist_id) & can_view_wishlist(profile)).first()
    if wishlist is None:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такой wishlist не существует или у вас нет прав для просмотра")
    wish = get_object_or_404(Wish, pk=path.wish_id, wishlist_id=path.wishlist_id)
    wish_reservation = get_object_or_404(WishReservation, wish=wish, profile=profile)
    wish_reservation.delete()
    return Status(HTTPStatus.OK, WishReserveDeleteResponse(
        wish=wish.id))


@wishlists_router.post(
    '/{wishlist_id}/grant/',
    response={
        HTTPStatus.NOT_FOUND: DetailSchema,
        HTTPStatus.BAD_REQUEST: DetailSchema,
        HTTPStatus.CREATED: WishListAccessResponse,
        HTTPStatus.CONFLICT: DetailSchema,
    }
)
def grant_wishlist_access(
        request: HttpRequest,
        wishlist_id: int,
        body: WishListAccessRequest,
):
    profile = request.auth
    grant_profile = get_object_or_404(TelegramProfile, telegram_user_id=body.profile)
    wishlist = WishList.objects.filter(Q(id=wishlist_id) & can_edit_wishlist(profile)).first()
    if wishlist is None:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такой wishlist не существует или у вас нет прав для просмотра")
    if grant_profile == wishlist.owner:
        raise HttpError(HTTPStatus.BAD_REQUEST, "Владелец вишлиста не может выдавать самому себе access")
    wishlist_access, created = WishListAccess.objects.get_or_create(
        wishlist=wishlist,
        profile=grant_profile,

    )
    if created:
        return Status(HTTPStatus.CREATED, wishlist_access)
    raise HttpError(HTTPStatus.CONFLICT, "Такой access для данного пользователя уже есть")


@wishlists_router.delete(
    '/{wishlist_id}/grant/',
    response={
        HTTPStatus.OK: WishListAccessDeleteResponse,
        HTTPStatus.NOT_FOUND: DetailSchema,
        HTTPStatus.BAD_REQUEST: DetailSchema,
    }
)
def revoke_wishlist_access(
        request: HttpRequest,
        wishlist_id: int,
        body: WishListAccessRequest,
):
    profile = request.auth
    wishlist = WishList.objects.filter(Q(id=wishlist_id) & can_edit_wishlist(profile)).first()
    if wishlist is None:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такой wishlist не существует или у вас нет прав")
    grant_profile = get_object_or_404(TelegramProfile, telegram_user_id=body.profile)
    if grant_profile == wishlist.owner:
        raise HttpError(HTTPStatus.BAD_REQUEST, "Владелец вишлиста не может выдавать самому себе access")
    wishlist_access = get_object_or_404(WishListAccess, wishlist=wishlist_id, profile=grant_profile)
    wishlist_access.delete()
    return Status(HTTPStatus.OK, WishListAccessDeleteResponse(
        wishlist=wishlist.id,
        profile=grant_profile.id,
    ))

@wishlists_router.get(
    "/{wishlist_id}/grant/",
    response={
        HTTPStatus.OK: List[WishListAccessResponse],
        HTTPStatus.NOT_FOUND: DetailSchema,
    }
)
def get_all_wishlist_access(
        request: HttpRequest,
        wishlist_id: int,
):
    profile = request.auth
    wishlist = WishList.objects.filter(Q(id=wishlist_id) & can_edit_wishlist(profile)).first()
    if wishlist is None:
        raise HttpError(HTTPStatus.NOT_FOUND, "Такой wishlist не существует или у вас нет прав")
    wishlist_access = WishListAccess.objects.filter(wishlist_id=wishlist_id)
    return Status(HTTPStatus.OK, wishlist_access)


@wishlists_router.get(
    '/someoneelse',
    response={
        HTTPStatus.OK: List[WishListResponse],
        HTTPStatus.NOT_FOUND: DetailSchema,
    }
)
def get_someone_else_wishlists(
        request: HttpRequest
):
    profile = request.auth
    wishlists = (WishList.objects.
                 prefetch_related('events').
                 filter(can_view_someone_else_wishlist(profile)))
    return Status(HTTPStatus.OK, wishlists)


@wishlists_router.get(
    "/{wishlist_id}/access_users/",
    response={
        HTTPStatus.OK: List[ProfileResponse],
        HTTPStatus.NOT_FOUND: DetailSchema,
    },
)
def get_wishlist_access_users(
    request: HttpRequest,
    wishlist_id: int,
):
    profile = request.auth
    wishlist = get_object_or_404(WishList, id=wishlist_id, owner=profile)
    profiles = TelegramProfile.objects.filter(wishlist_accesses__wishlist=wishlist)
    return Status(HTTPStatus.OK, list(profiles))


@wishlists_router.get(
    "/{wishlist_id}/events/",
    response={
        HTTPStatus.OK: List[EventResponse],
        HTTPStatus.NOT_FOUND: DetailSchema,
    }
)
def get_wishlist_events(
    request: HttpRequest,
    wishlist_id: int,
):
    profile = request.auth
    wishlist = WishList.objects.filter(
        Q(pk=wishlist_id) & can_view_wishlist(profile)
    ).first()
    if not wishlist:
        raise HttpError(
            HTTPStatus.NOT_FOUND,
            "Такого вишлиста нет либо у вас нет к нему доступа",
        )
    events = Event.objects.filter(wishlist=wishlist).order_by("starts_at")
    return Status(HTTPStatus.OK, list(events))


@wishlists_router.get(
    "/{wishlist_id}/unadded_profiles/",
    response={
        HTTPStatus.OK: List[ProfileResponse],
        HTTPStatus.NOT_FOUND: DetailSchema,
    },
)
def get_wishlist_unadded_profiles(request: HttpRequest, wishlist_id: int):
    profile = request.auth
    wishlist = get_object_or_404(WishList, id=wishlist_id, owner=profile)
    profiles = (
        TelegramProfile.objects.exclude(pk=profile.pk)
        .exclude(wishlist_accesses__wishlist=wishlist)
        .order_by("id")
    )
    return Status(HTTPStatus.OK, list(profiles))
