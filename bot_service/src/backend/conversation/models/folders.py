from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel


class FolderCreateRequest(BaseModel):
    name: str
    user_id: str


class FolderUpdateRequest(BaseModel):
    name: str


class AddThreadToFolderRequest(BaseModel):
    folder_id: int
    thread_id: int
    user_id: str


class RemoveThreadFromFolderRequest(BaseModel):
    folder_id: int
    thread_id: int


class FolderResponse(BaseModel):
    id: int
    name: str
    user_id: Optional[str]
    created_at: datetime
    updated_at: datetime


class FolderListResponse(BaseModel):
    folders: List[dict]
    status: str = "success"
