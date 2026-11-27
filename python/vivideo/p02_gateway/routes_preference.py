"""P02 偏好管理路由：长期偏好增改删与提议筛选/确认/忽略/合并。"""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, StringConstraints

from ..p05_preference import PreferenceService
from .zmq_client import Space

router = APIRouter(prefix='/api/spaces/{space_id}')
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class TraitInput(BaseModel):
    text: Text


class TraitEdit(TraitInput):
    expected_text: Text


class ProposalPatch(BaseModel):
    action: Literal['confirm', 'ignore']
    edited_text: Text | None = None


@router.get('/traits')
def list_traits(space_id: Space):
    return {'traits': PreferenceService.list_traits(space_id)}


@router.post('/traits', status_code=201)
def add_trait(space_id: Space, request: TraitInput):
    return {'traits': PreferenceService.add_trait(space_id, request.text)}


@router.patch('/traits/{trait_id}')
def edit_trait(space_id: Space, trait_id: UUID, request: TraitEdit):
    return {'traits': PreferenceService.edit_trait(space_id, str(trait_id), request.text, request.expected_text)}


@router.delete('/traits/{trait_id}', status_code=204)
def delete_trait(space_id: Space, trait_id: UUID):
    PreferenceService.delete_trait(space_id, str(trait_id))


@router.get('/trait-proposals')
def list_proposals(
    space_id: Space,
    session_id: UUID | None = None,
    status: Literal['pending', 'confirmed', 'ignored', 'merged'] | None = None,
):
    return {
        'proposals': PreferenceService.list_proposals(
            space_id,
            session_id=str(session_id) if session_id else None,
            status=status,
        )
    }


@router.patch('/trait-proposals/{proposal_id}')
def patch_proposal(space_id: Space, proposal_id: UUID, request: ProposalPatch):
    return PreferenceService.confirm_trait(space_id, str(proposal_id), request.action, request.edited_text)
