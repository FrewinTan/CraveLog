"""Public collection discussions; authenticated writes use owner-checked RPCs."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from .repository import Repository
from .supabase.auth import ACCESS_COOKIE, REFRESH_COOKIE, current_user

router = APIRouter(prefix='/api/forum', tags=['forum'])


class PostText(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: Annotated[str, Field(min_length=3, max_length=160)]
    body: Annotated[str, Field(max_length=5000)] = ''

    @field_validator('title')
    @classmethod
    def title_text(cls, value):
        if len(value.strip()) < 3:
            raise ValueError('Add a title with at least 3 characters.')
        return value.strip()


class CollectionPost(PostText):
    food_ids: Annotated[list[UUID], Field(min_length=1, max_length=20)]

    @field_validator('food_ids')
    @classmethod
    def distinct_foods(cls, value):
        if len(set(value)) != len(value):
            raise ValueError('Select each food find only once.')
        return value


class Comment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    body: Annotated[str, Field(min_length=1, max_length=3000)]
    parent_id: UUID | None = None

    @field_validator('body')
    @classmethod
    def body_text(cls, value):
        if not value.strip():
            raise ValueError('Write a comment before posting.')
        return value.strip()


class Vote(BaseModel):
    model_config = ConfigDict(extra='forbid')
    value: Literal[-1, 0, 1]

    @field_validator('value', mode='before')
    @classmethod
    def integer_vote(cls, value):
        if type(value) is not int:
            raise ValueError('Choose a vote of -1, 0 or 1.')
        return value


class PublicForumRepository(Repository):
    """Public reads let PostgREST validate the JWT, avoiding a separate Auth round trip."""

    def __init__(self, request, response):
        self.request, self.response = request, response
        super().__init__(request.app.state.supabase, request.cookies.get(ACCESS_COOKIE))
        if not self.access_token and request.cookies.get(REFRESH_COOKIE):
            self.restore_session()

    def restore_session(self):
        try:
            current_user(self.request, self.response)
            self.access_token = self.request.state.access_token
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            self.access_token = None

    def rpc(self, name, **body):
        try:
            return super().rpc(name, **body)
        except HTTPException as exc:
            if exc.status_code != 401 or not self.access_token:
                raise
        # Refresh only after the Data API rejects a token. Never cache this failure.
        self.supabase.verified_users.discard(self.access_token)
        self.restore_session()
        try:
            return super().rpc(name, **body)
        except HTTPException as exc:
            if exc.status_code != 401 or not self.access_token:
                raise
        # A rejected session may still read the public forum anonymously.
        self.access_token = None
        return super().rpc(name, **body)


def public_repository(request: Request, response: Response):
    return PublicForumRepository(request, response)


def private_repository(request: Request, user=Depends(current_user)):
    return Repository(request.app.state.supabase, request.state.access_token)


def call(store, name, **body):
    try:
        return store.rpc(f'forum_{name}', **body)
    except LookupError:
        raise HTTPException(404, 'This post or comment is no longer available.') from None
    except ValueError as exc:
        raise HTTPException(409, 'The action could not be completed. Check your selection or reopen the discussion.') from exc
    except HTTPException as exc:
        if exc.status_code >= 500:
            raise HTTPException(503, 'The community is temporarily unavailable. Please try again shortly.') from None
        raise


@router.get('/posts')
def feed(sort: Literal['new', 'top'] = 'new', q: str = Query('', max_length=200),
         offset: int = Query(0, ge=0, le=10000), store=Depends(public_repository)):
    return call(store, 'feed', p_sort=sort, p_query=q, p_offset=offset, p_limit=20)


@router.get('/posts/{post_id}')
def thread(post_id: UUID, offset: int = Query(0, ge=0, le=10000), store=Depends(public_repository)):
    result = call(store, 'thread', p_id=str(post_id), p_offset=offset, p_limit=50)
    if result is None:
        raise HTTPException(404, 'This post is no longer available.')
    return result


@router.post('/posts', status_code=201)
def create(body: CollectionPost, store=Depends(private_repository)):
    return call(store, 'create', p_title=body.title, p_body=body.body,
                p_food_ids=[str(value) for value in body.food_ids])


@router.post('/posts/{post_id}/comments', status_code=201)
def comment(post_id: UUID, body: Comment, store=Depends(private_repository)):
    return call(store, 'comment', p_post_id=str(post_id), p_body=body.body,
                p_parent_id=str(body.parent_id) if body.parent_id else None)


@router.post('/posts/{post_id}/vote')
def vote(post_id: UUID, body: Vote, store=Depends(private_repository)):
    return call(store, 'vote', p_post_id=str(post_id), p_value=body.value)


@router.post('/{kind}/{item_id}/delete')
def delete(kind: Literal['posts', 'comments'], item_id: UUID, store=Depends(private_repository)):
    if not call(store, 'delete', p_kind='post' if kind == 'posts' else 'comment', p_id=str(item_id)):
        raise HTTPException(404, 'This post or comment is no longer available.')
    return {'deleted': True}


class SaveFood(BaseModel):
    model_config = ConfigDict(extra='forbid')
    food_index: Annotated[StrictInt, Field(ge=0, le=19)]


@router.post('/posts/{post_id}/save')
def save_food(post_id: UUID, body: SaveFood, store=Depends(private_repository)):
    return call(store, 'save', p_post_id=str(post_id), p_food_index=body.food_index)


@router.post('/posts/{post_id}/edit')
def edit_post(post_id: UUID, body: PostText, store=Depends(private_repository)):
    return call(store, 'edit', p_post_id=str(post_id), p_title=body.title, p_body=body.body)
