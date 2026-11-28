from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel


class ConversationSearchChunks(BaseModel):
    chunks: List = []


class ConversationResponse(BaseModel):
    content: str
    thread_id: int
    message_id: int
    meta_data: ConversationSearchChunks
    follow_up_question: Optional[str] = ""
    created_at: datetime = None
    response_time: datetime = None
    timings: Optional[dict] = None
    # chunks: List[SearchResult]


class ConversationStreamingResponse(BaseModel):
    content: str
    thread_id: int
    message_id: int
    meta_data: ConversationSearchChunks
    streaming_is_complete: bool
    follow_up_question: Optional[str] = ""
    response_time: datetime = None


class ThreadListResponse(BaseModel):
    threads: List[dict]
    metadata: dict
    pagination: dict


class MessageListResponse(BaseModel):
    messages: List[dict]
    metadata: dict
    pagination: dict


class ThreadUpdateResponse(BaseModel):
    thread_id: str
    status: str
    message: str


class MessageUpdateResponse(BaseModel):
    message_id: str
    status: str
    message: str


class ThreadDeleteResponse(BaseModel):
    message: str
    thread_id: int
    acknowledged: bool


class ErrorResponse(BaseModel):
    detail: str
