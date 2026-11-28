from common.logger import logger
from database.manager import DatabaseServiceManager
from exceptions.db import MessageNotFoundError, NotValidThreadError, ThreadNotFoundError
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, inspect
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, declarative_base
from sqlalchemy.sql import func
from typing import List
import ast

# metadata = MetaData(schema="public")
# Base = declarative_base(metadata=metadata)
Base = declarative_base()


class Folder(Base):
    __tablename__ = "folders"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    user_id = Column(String, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
    threads = Column(String, nullable=True)

    def object_as_dict(obj):
        return {c.key: getattr(obj, c.key) for c in inspect(obj).mapper.column_attrs}


class Thread(Base):
    __tablename__ = "threads"

    id = Column(Integer, primary_key=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now())
    meta_data = Column(JSON, nullable=True, default={})
    title = Column(String, nullable=True)
    user_id = Column(String, nullable=True)

    # messages = relationship("Messages", back_populates="thread")

    def object_as_dict(obj):
        return {c.key: getattr(obj, c.key) for c in inspect(obj).mapper.column_attrs}


class Messages(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True)
    thread_id = Column(Integer, ForeignKey(Thread.id, ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime, server_default=func.now())  # time of the query from the user
    updated_at = Column(DateTime, server_default=func.now())  # time of the response from the LLM
    input = Column(String, nullable=True)
    output = Column(String, nullable=True)
    meta_data = Column(JSON, nullable=True, default={})

    # thread = relationship("Thread", back_populates="messages")

    def object_as_dict(obj):
        return {c.key: getattr(obj, c.key) for c in inspect(obj).mapper.column_attrs}

class Feedback(Base):
    __tablename__ = "askanswers_feedback"

    id = Column(Integer, primary_key=True)
    email_id = Column(String, nullable=False)
    question = Column(String, nullable=True)
    response = Column(String, nullable=True)
    url = Column(String, nullable=True)
    tag = Column(String, nullable=True)
    comment = Column(String, nullable=True)
    feedback_type = Column(String, nullable=False)
    message_id = Column(String, nullable=True)
    time = Column(DateTime(timezone=True), server_default=func.now())

    def object_as_dict(obj):
        return {c.key: getattr(obj, c.key) for c in inspect(obj).mapper.column_attrs}


class ConversationModelService:
    def __init__(self, database_service_manager: DatabaseServiceManager) -> None:
        super().__init__()
        self.database_manager = database_service_manager
        self.current_db = self.database_manager.postgres_db_service()
        self.engine = self.current_db.engine

        try:
            if Base:
                logger.info("Trying creating base tables for conversation..")

                # with self.current_db .get_custom_db_contxt_session(self.engine) as e:
                #     e.execute(CreateSchema(name="public", if_not_exists=True))
                Base.metadata.create_all(bind=self.engine)

        except BaseException as e:
            error = {"ERROR": e}
            logger.critical(f"Could not create base tables for conversation due to \n {error}, db operation won't work!", exc_info=1)

    def add_message(self, db: Session, input: str, output: str, thread_id: str, **kwargs) -> Messages:
        try:
            message = Messages(input=input, output=output, thread_id=thread_id, meta_data=kwargs)
            db.add(message)
            db.commit()
            db.refresh(message)
            return message
        except DBAPIError as e:
            raise NotValidThreadError("Thread not found")

    def update_message_output(self, db: Session, message_id: int, output: str, meta_data: dict = {}, updated_at: DateTime = None) -> Messages | None:
        """Updates a message's output and updated_at timestamp"""
        try:
            message = db.query(Messages).filter(Messages.id == message_id).first()
            if message:
                message.output = output
                message.updated_at = updated_at if updated_at is not None else func.now()
                message.meta_data = meta_data
                db.commit()
                db.refresh(message)
            return message
        except DBAPIError as e:
            raise MessageNotFoundError("Message not found")

    def get_message(self, db: Session, message_id: int) -> Messages | None:
        try:
            return db.query(Messages).filter(Messages.id == message_id).first()

        except DBAPIError as e:
            raise MessageNotFoundError("Message not found")

    def add_thread(self, db: Session, user_id: str, title: str, meta_data: dict = {}) -> Thread:
        try:
            thread = Thread(user_id=user_id, title=title, meta_data=meta_data)
            db.add(thread)
            db.commit()
            db.refresh(thread)
            return thread

        except DBAPIError as e:
            raise NotValidThreadError("Thread not found")

    def update_thread(self, db: Session, thread_id: int, meta_data: dict = {}, title: str = "") -> Thread | None:
        """
        Updates a thread entry with new metadata and/or title.

        Args:
            thread_id: ID of the thread to update
            meta_data: Optional dictionary of metadata to update/merge
            title: Optional new title for the thread

        Returns:
            Updated Thread object or None if thread not found
        """
        try:
            thread = db.query(Thread).filter(Thread.id == thread_id).first()

            if thread:
                if meta_data is not None:
                    # Merge new metadata with existing metadata
                    updated_meta_data = dict(thread.meta_data or {})
                    updated_meta_data.update(meta_data)
                    thread.meta_data = updated_meta_data

                if title is not None and title != "":
                    thread.title = title

                db.commit()
                db.refresh(thread)
            return thread
        except DBAPIError as e:
            raise ThreadNotFoundError("Thread not found")

    def get_threads(self, db: Session, user_id: int, page: int = 1, page_size: int = 20):
        """
        Retrieve conversation threads with pagination.

        Args:
            user_id: ID of the user whose threads to fetch
            page: Page number (1-based)
            page_size: Number of items per page

        Returns:
            Tuple of (threads list, total count)
        """
        offset = (page - 1) * page_size

        # Get total count
        messages_per_thread = []
        total_count = db.query(Thread).filter(Thread.user_id == user_id).count()
        # Get paginated threads
        threads = db.query(Thread).filter(Thread.user_id == user_id).order_by(Thread.created_at.desc()).offset(offset).limit(page_size).all()

        for thread in threads:
            total_count_message_per_thread = db.query(Messages).filter(Messages.thread_id == thread.id).count()
            messages_per_thread.append({thread.id: total_count_message_per_thread})

        return threads, total_count, messages_per_thread

    def get_messages(self, db: Session, thread_id: int, page: int = 1, page_size: int = 20):
        """
        Retrieve messages for a thread with pagination.
        """
        total_count = db.query(Messages).filter(Messages.thread_id == thread_id).count()

        messages = db.query(Messages).filter(Messages.thread_id == thread_id).order_by(Messages.id.asc()).offset((page - 1) * page_size).limit(page_size).all()

        return messages, total_count

    def delete_thread(self, db: Session, thread_id: int, user_id: str) -> bool:
        """Deletes a thread entry"""
        result = db.query(Thread).filter(Thread.id == thread_id, Thread.user_id == user_id).delete()
        db.commit()
        return bool(result)

    # Folder Operations - Basic CRUD only
    def add_folder(self, db: Session, name: str, user_id: str) -> Folder:
        try:
            folder = Folder(name=name, user_id=user_id, threads="")
            db.add(folder)
            db.commit()
            db.refresh(folder)
            return folder
        except DBAPIError as e:
            logger.error(f"Error adding folder: {e}")
            raise

    def get_folder_by_id(self, db: Session, folder_id: int) -> Folder | None:
        return db.query(Folder).filter(Folder.id == folder_id).first()

    def get_folders(self, db: Session, user_id: str) -> List[Folder]:
        return db.query(Folder).filter(Folder.user_id == user_id).order_by(Folder.created_at.desc()).all()

    def update_folder(self, db: Session, folder_id: int, **kwargs) -> Folder | None:
        folder = db.query(Folder).filter(Folder.id == folder_id).first()
        if folder:
            for key, value in kwargs.items():
                if hasattr(folder, key):
                    if key == 'threads':
                        folder.threads=kwargs.get("threads")
                        continue
                    setattr(folder, key, value)
            db.commit()
            db.refresh(folder)
        return folder

    def delete_folder(self, db: Session, folder_id: int) -> bool:
        result = db.query(Folder).filter(Folder.id == folder_id).delete()
        db.commit()
        return bool(result)

    def get_all_folders_with_threads_and_messages(self, db: Session, user_id: str):
        """
        Fetches all folders for a user along with their threads and messages.
        
        Args:
            db: Database session
            user_id: User ID
            
        Returns:
            List of folder dictionaries with nested thread and message data
        """
        folders = self.get_folders(db, user_id)
        
        folder_list = []
        for folder in folders:

            folder_dict = {
                "id": folder.id,
                "name": folder.name,
                "created_at": folder.created_at,
                "updated_at": folder.updated_at,
                "threads": []
            }

            # Get thread objects from thread IDs stored in folder
            thread_ids = ast.literal_eval(folder.threads) if folder.threads else []
            if thread_ids:
                threads = db.query(Thread).filter(Thread.id.in_(thread_ids)).order_by(Thread.created_at.desc()).all()
                
                for thread in threads:
                    thread_dict = {
                        "id": thread.id,
                        "title": thread.title,
                        "created_at": thread.created_at,
                        "updated_at": thread.updated_at,
                        "user_id": thread.user_id,
                        "meta_data": thread.meta_data,
                        "messages": []
                    }

                    # get_messages returns (messages_list, total_count)
                    messages, total_count = self.get_messages(db, thread.id, page=1, page_size=100)

                    for message in messages:
                        thread_dict["messages"].append({
                            "id": message.id,
                            "input": message.input,
                            "output": message.output,
                            "created_at": message.created_at,
                            "updated_at": message.updated_at,
                            "meta_data": message.meta_data
                        })
                    
                    folder_dict["threads"].append(thread_dict)
            
            folder_list.append(folder_dict)

        return folder_list

    def bulk_delete_threads(self, db: Session, user_id: str):
        """
        Bulk delete all threads for a user and their associated messages.
        
        Args:
            db: Database session
            user_id: User ID
        """
        # First, collect all thread IDs for this user
        thread_ids = [thread.id for thread in db.query(Thread.id).filter(Thread.user_id == user_id).all()]

        # Delete all messages that belong to these threads
        db.query(Messages).filter(Messages.thread_id.in_(thread_ids)).delete()

        # Delete the threads themselves
        result = db.query(Thread).filter(Thread.id.in_(thread_ids)).delete()

        db.commit()
        return bool(result)

    def bulk_delete_folders(self, db: Session, user_id: str):
        """
        Bulk delete all folders for a user.
        
        Args:
            db: Database session
            user_id: User ID
        """
        result = db.query(Folder).filter(Folder.user_id == user_id).delete()
        db.commit()
        return bool(result)

    def add_feedback(self, db: Session, email_id: str, question: str, response: str, url: str, tag: str, comment: str, feedback_type: str, message_id: str):
        """
        Add feedback for a message by its ID

        Args:
            db: Database Session
            email_id: Email ID of the user adding the feedback
            question: User query
            response: LLM generated response
            URL: url
            tag: tag
            comment: Comment submitted by user
            feedback_type: Up / Down
            message_id: ID of the message we need to save feedback for
        """
        try:
            feedback = Feedback(
                email_id=email_id,
                question=question,
                response=response,
                url=url,
                tag=tag,
                comment=comment,
                feedback_type=feedback_type,
                message_id=message_id)
            db.add(feedback)
            db.commit()
            db.refresh(feedback)
            return feedback
        except DBAPIError as e:
            logger.error(f"Error adding folder: {e}")
            raise

    def get_feedback_by_message_id(self, db: Session, message_id: str):
        """
        Get feedback for a message by its ID

        Args:
            db: Database Session
            message_id: ID of the message we need to fetch feedback for
        """
        try:
            result = db.query(Feedback).filter(Feedback.message_id == message_id).first()
            return result
        except DBAPIError as e:
            logger.error(f"Error fetching feedback for message_id: {e}")
            return None

    def delete_thread_from_all_folders(self, db: Session, thread_id: str, user_id: str):
        """
        Delete thread from all folders

        Args:
            db: Database Session
            thread_id: ID of the thread to be deleted from all folders
            user_id: ID of the user that has these threads and folders
        """

        folders = self.get_folders(db, user_id)

        for folder in folders:

            # Get thread objects from thread IDs stored in folder
            thread_ids = ast.literal_eval(folder.threads) if folder.threads else []
            if thread_ids:
                if thread_id in thread_ids:
                    thread_ids.remove(thread_id)
                    self.update_folder(
                        db=db,
                        folder_id=folder.id,
                        threads=str(thread_ids)
                    )
                    continue
        return True