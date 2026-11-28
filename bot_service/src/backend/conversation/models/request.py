from conversation.models.interface import UserRoles
from pydantic import BaseModel


class ConversationRequest(BaseModel):
    """Conversation request model"""

    query: str
    thread_id: int = 0
    role: UserRoles = UserRoles.customers.value
    user_id: str

class ThreadUpdateRequest(BaseModel):
    """Thread update request model"""

    thread_id: int
    meta_data: dict = {}
    title: str = ""
    folder_id: int = 0
    user_id: str


class AddFolderRequest(BaseModel):
    """Folder update request model"""

    email_id: str
    question: str
    response: str
    url: str
    tag: str
    comment: str = ""
    feedback_type: str
    message_id: str
