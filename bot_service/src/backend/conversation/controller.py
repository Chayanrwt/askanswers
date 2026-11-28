from common.controller import RestController
from fastapi import APIRouter, BackgroundTasks, Query
from sqlalchemy import text
from common.pagination import sanitize_pagination
from common.logger import logger
from common.security import validate_folder_name
from conversation.db_model import ConversationModelService
from conversation.manager import ConversationServiceManager
from conversation.models.request import ConversationRequest, ThreadUpdateRequest, AddFolderRequest
from conversation.models.response import (
    ConversationResponse,
    ErrorResponse,
    MessageListResponse,
    ThreadDeleteResponse,
    ThreadListResponse,
    ThreadUpdateResponse,
)
from conversation.models.folders import (
    FolderListResponse,
    FolderResponse,
)
from time import perf_counter
from database.manager import DatabaseServiceManager
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse


class ConversationRestController(RestController):
    """Implements conversation REST controller"""

    def __init__(
        self,
        config,
        conversation_service_manager: ConversationServiceManager,
        database_manager: DatabaseServiceManager,
        conversation_model_service: ConversationModelService,
    ) -> None:
        super().__init__()
        self._conversation_service_manager = conversation_service_manager
        self.database_service = database_manager
        self.current_db = self.database_service.postgres_db_service()
        self.conversation_db_model_service = conversation_model_service
        self.config = config

    def prepare(self, app: APIRouter) -> None:

        @app.post(
            "/converse",
            response_model=ConversationResponse,
            status_code=status.HTTP_200_OK,
            tags=["CONVERSATION"],
        )
        async def converse(request: Request, background_tasks: BackgroundTasks, conversation_request: ConversationRequest = Depends(), db=Depends(self.current_db.get_gen_db)) -> ConversationResponse:
            """Process a non-streaming conversation request

            Parameters:
            - query (str): The user's question or input text
            - thread_id (int): Optional thread ID to continue an existing conversation (defaults to 0)
            - role (str): Role of the user for accessing Knowledge Bases
            - user_id (str): User ID 

            Returns:
            - ConversationResponse containing AI response, thread ID, message ID and search chunks
            """
            try:
                logger.info(f"Received conversation request: {conversation_request}")

                # Measure end-to-end latency for the /converse endpoint
                start_time = perf_counter()
                conv_response = await self._conversation_service_manager.converse(conversation_request, db)
                elapsed = perf_counter() - start_time
                logger.info(f"/converse completed in {elapsed:.3f} seconds")

                # FR-4: Background DB write — persist message output after response is sent
                background_tasks.add_task(
                    self._conversation_service_manager.persist_message_output,
                    message_id=conv_response.message_id,
                    output=conv_response.content,
                    meta_data={"chunks": [c for c in conv_response.meta_data.chunks], "resolved": False, "is_follow_up": False},
                    updated_at=conv_response.response_time,
                )

                return conv_response

            except Exception as e:
                logger.error(f"Could not process conversation request due to {e}", exc_info=1)
                raise HTTPException(
                    detail=f"Could not process conversation request due to {e}",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

        @app.get(
            "/threads",
            response_model=ThreadListResponse,
            status_code=status.HTTP_200_OK,
            tags=["CONVERSATION"],
            summary="Retrieve conversation threads in a paginated manner.",
        )
        async def get_threads(
            request: Request,
            user_id: str,
            page: int = 1,
            page_size: int = 20,
            db=Depends(self.current_db.get_gen_db)
        ) -> ThreadListResponse:
            """Retrieve conversation threads for a user

            Parameters:
            - user_id (int): ID of user to get threads for
            - page (int): Page number for pagination (default: 1)
            - page_size (int): Number of threads per page (default: 20)
            - db (Session): Database session

            Returns:
            - ThreadListResponse with list of threads and pagination info
            """
            try:
                threads, total_count, messages_per_threads = self.conversation_db_model_service.get_threads(db=db, user_id=user_id, page=page, page_size=page_size)

                total_pages = (total_count + page_size - 1) // page_size

                thread_items = [
                    {
                        "id": thread.id,
                        "title": thread.title,
                        "created_at": thread.created_at,
                        "user_id": thread.user_id,
                        "total_messages": messages_per_thread_dict.get(thread.id, 0),
                    }
                    for thread, messages_per_thread_dict in zip(threads, messages_per_threads)
                ]

                return ThreadListResponse(threads=thread_items, metadata={}, pagination={"page": page, "page_size": page_size, "total_items": total_count, "total_pages": total_pages})

            except Exception as e:
                logger.critical(f"Could not process threads retrieval request due to {e}", exc_info=1)
                raise HTTPException(detail="Internal server error while retrieving threads", status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)


        @app.get(
            "/threads/{thread_id}/messages",
            response_model=MessageListResponse,
            status_code=status.HTTP_200_OK,
            tags=["CONVERSATION"],
            summary="Retrieve messages for a specific thread in a paginated manner.",
        )
        async def get_messages(
            thread_id: str,
            request: Request,
            page: int = 1,
            page_size: int = 20,
            db=Depends(self.current_db.get_gen_db)
        ) -> MessageListResponse:
            """Retrieve messages from a specific thread

            Parameters:
            - thread_id (int): ID of thread to get messages from
            - page (int): Page number for pagination (default: 1)
            - page_size (int): Number of messages per page (default: 20)
            - db (Session): Database session

            Returns:
            - MessageListResponse with list of messages and pagination info
            """
            try:
                messages, total_count = self.conversation_db_model_service.get_messages(db=db, thread_id=thread_id, page=page, page_size=page_size)

                total_pages = (total_count + page_size - 1) // page_size

                message_items = []
                for message in messages:
                    message_feedback = self.conversation_db_model_service.get_feedback_by_message_id(db=db, message_id=message.id)
                    message_items.append(
                        {
                            "id": message.id,
                            "input": message.input,
                            "output": message.output,
                            "created_at": message.created_at,
                            "response_time": message.updated_at,
                            "meta_data": message.meta_data.get("meta_data") or {},
                            "is_follow_up": message.meta_data.get("meta_data", {}).get("is_follow_up", False),
                            "feedback_type": message_feedback.feedback_type if message_feedback else "",
                            "feedback_comment": message_feedback.comment if message_feedback else ""
                        }
                    )

                return MessageListResponse(messages=message_items, metadata={}, pagination={"page": page, "page_size": page_size, "total_items": total_count, "total_pages": total_pages})

            except Exception as e:
                logger.critical(f"Could not process messages retrieval request due to {e}", exc_info=1)
                raise HTTPException(detail="Internal server error while retrieving messages", status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)


        @app.patch(
            "/threads/{thread_id}",
            response_model=ThreadUpdateResponse,
            status_code=status.HTTP_200_OK,
            tags=["CONVERSATION"],
            summary="Update a conversation thread (metadata, title, or folder_id).",
        )
        async def update_thread(request: Request, thread_update_request: ThreadUpdateRequest, db=Depends(self.current_db.get_gen_db)):
            try:
                updated_thread = await self._conversation_service_manager.update_thread(
                    db=db, 
                    thread_id=thread_update_request.thread_id, 
                    meta_data=thread_update_request.meta_data, 
                    title=thread_update_request.title,
                    folder_id=thread_update_request.folder_id,
                    user_id=thread_update_request.user_id
                )
                if updated_thread:
                    return ThreadUpdateResponse(
                        thread_id=str(updated_thread.id),
                        status="success",
                        message="Thread updated successfully",
                    )
            except Exception as e:
                logger.critical(f"Could not process thread update request due to {e}", exc_info=1)
                raise HTTPException(detail=f"Error updating thread: {str(e)}", status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)


        @app.delete(
            "/threads/{thread_id}",
            responses={
                status.HTTP_200_OK: {"model": ThreadDeleteResponse},
                status.HTTP_400_BAD_REQUEST: {"model": ErrorResponse},
                status.HTTP_500_INTERNAL_SERVER_ERROR: {"model": ErrorResponse},
            },
            status_code=status.HTTP_200_OK,
            tags=["CONVERSATION"],
            summary="Delete a conversation thread by its ID.",
        )
        async def delete_thread(request: Request, thread_id: str, user_id: str, db=Depends(self.current_db.get_gen_db)):
            """Delete a conversation thread and all its messages

            Parameters:
            - thread_id (str): ID of thread to delete
            - user_id (str): ID of the thread's user

            Returns:
            - ThreadDeleteResponse confirming deletion
            - ErrorResponse if thread not found or other error occurs
            """
            try:
                resp = self._conversation_service_manager.delete_thread(db=db, thread_id=thread_id, user_id=user_id)
                if resp:
                    return ThreadDeleteResponse(message="Thread deleted successfully", thread_id=thread_id, acknowledged=resp)
                else:
                    return ValueError("Thread not found")

            except ValueError as e:
                raise HTTPException(detail=str(e), status_code=status.HTTP_400_BAD_REQUEST)
            except Exception as e:
                logger.error(f"Could not process thread deletion request due to {e}", exc_info=1)
                raise HTTPException(detail="Internal server error while deleting thread", status_code=status.HTTP_500_INTERNAL_SERVER_ERROR)

        # Folder Endpoints
        @app.post(
            "/folder",
            response_model=FolderResponse,
            status_code=status.HTTP_201_CREATED,
            tags=["FOLDERS"],
            summary="Create a new folder.",
        )
        async def create_folder(request: Request, folder_name: str, user_id: int | str, db=Depends(self.current_db.get_gen_db)):
            try:
                validate_name = validate_folder_name(folder_name)

                folder = self._conversation_service_manager.create_folder(
                    db=db, 
                    folder_name=folder_name, 
                    user_id=user_id
                )
                return FolderResponse(
                    id=folder.id,
                    name=folder.name,
                    user_id=folder.user_id,
                    created_at=folder.created_at,
                    updated_at=folder.updated_at
                )
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error(f"Error creating folder: {e}")
                raise HTTPException(status_code=500, detail=str(e))


        @app.get(
            "/folders",
            response_model=FolderListResponse,
            status_code=status.HTTP_200_OK,
            tags=["FOLDERS"],
            summary="Get all folders with threads and messages.",
        )
        async def get_folders(request: Request, user_id: int | str, db=Depends(self.current_db.get_gen_db)):
            try:
                folders = self.conversation_db_model_service.get_all_folders_with_threads_and_messages(db=db, user_id=user_id)
                return FolderListResponse(folders=folders)
            except Exception as e:
                logger.error(f"Error fetching folders: {e}")
                raise HTTPException(status_code=500, detail=str(e))


        @app.put(
            "/folder",
            response_model=FolderResponse,
            status_code=status.HTTP_200_OK,
            tags=["FOLDERS"],
            summary="Update folder name.",
        )
        async def update_folder(request: Request, folder_id: int, folder_name: str, db=Depends(self.current_db.get_gen_db)):
            try:

                validated_name = validate_folder_name(folder_name)    

                folder = self._conversation_service_manager.update_folder_name(
                    db=db,
                    folder_id=folder_id,
                    name=validated_name
                )
                return FolderResponse(
                    id=folder.id,
                    name=folder.name,
                    user_id=folder.user_id,
                    created_at=folder.created_at,
                    updated_at=folder.updated_at
                )
            except ValueError as e:
                raise HTTPException(status_code=404, detail=str(e))
            except Exception as e:
                logger.error(f"Error updating folder: {e}")
                raise HTTPException(status_code=500, detail=str(e))


        @app.delete(
            "/folder_thread",
            status_code=status.HTTP_200_OK,
            tags=["FOLDERS"],
            summary="Remove thread from folder.",
        )
        async def remove_thread_from_folder(request: Request, folder_id: int, thread_id: int, db=Depends(self.current_db.get_gen_db)):
            try:
                folder = self._conversation_service_manager.remove_thread_from_folder(
                    db=db,
                    folder_id=folder_id,
                    thread_id=thread_id,
                )
                return {"status": "success", "folder_id": folder.id}
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            except Exception as e:
                logger.error(f"Error removing thread from folder: {e}")
                raise HTTPException(status_code=500, detail=str(e))

        @app.delete(
            "/folder",
            status_code=status.HTTP_200_OK,
            tags=["FOLDERS"],
            summary="Delete a folder.",
        )
        async def delete_folder(request: Request, folder_id: int, db=Depends(self.current_db.get_gen_db)):
            try:
                success = self._conversation_service_manager.delete_folder(db=db, folder_id=folder_id)
                if not success:
                    raise HTTPException(status_code=404, detail="Folder not found")
                return {"status": "success", "acknowledged": success}
            except Exception as e:
                logger.error(f"Error deleting folder: {e}")
                raise HTTPException(status_code=500, detail=str(e))

        @app.delete(
            "/bulk",
            status_code=status.HTTP_200_OK,
            tags=["FOLDERS", "CONVERSATION"],
            summary="Bulk delete all threads or folders for a user.",
        )
        async def bulk_delete(request: Request, bulk_delete_type: str, user_id: int | str, db=Depends(self.current_db.get_gen_db)):
            try:
                success = self._conversation_service_manager.bulk_delete(db=db, bulk_delete_type=bulk_delete_type, user_id=user_id)
                return {"status": "success", "acknowledged": success, "message": f"Successfully deleted all {bulk_delete_type} for the user {user_id}."}
            except Exception as e:
                logger.error(f"Error deleting bulk {bulk_delete_type} for user {user_id}: {e}")
                raise HTTPException(status_code=500, detail=str(e))
            

        @app.get(
                "/search",
                status_code=status.HTTP_200_OK,
                tags=["CONVERSATION"],
        )
        async def search_messages(
            user_id: str = Query(...),
            q: str = Query(...),
            page: int = Query(1),
            page_size: int = Query(20),
            db = Depends(self.current_db.get_gen_db)
        ):
            try:
               
                if not q.strip():
                    return{
                        "results": [],
                        "pagination":{
                            "page": page,
                            "page_size": page_size,
                            "has_more": False
                        }
                    }
                page, page_size = sanitize_pagination(page, page_size)
                offset = (page - 1) * page_size

                search_query = text("""
                    SELECT
                        m.id AS message_id,
                        m.thread_id,
                                    
                        GREATEST(        
                            ts_rank(
                                m.search_vector,
                                websearch_to_tsquery('simple',:q)
                        ),
                        CASE
                            WHEN LOWER(COALESCE(m.input, '')) LIKE LOWER(:like_q) 
                                    OR LOWER(COALESCE(m.output, '')) LIKE LOWER(:like_q)
                            THEN 0.1
                            ELSE 0
                        END
                        )AS rank
                                    
                    FROM messages m
                    JOIN threads t 
                        ON t.id = m.thread_id
                    WHERE
                        t.user_id = :user_id
                        AND(
                            m.search_vector @@ websearch_to_tsquery('simple',:q)
                            OR LOWER(COALESCE(m.input, '')) LIKE LOWER(:like_q) 
                            OR LOWER(COALESCE(m.output, '')) LIKE LOWER(:like_q)
                        ) 
                        AND m.search_vector @@ websearch_to_tsquery('simple',:q)                                
                    ORDER BY rank DESC, m.created_at DESC
                    LIMIT :limit OFFSET :offset
                """)
            
                result = db.execute(
                    search_query,
                    {
                    "q": q,
                    "like_q": f"%{q}%",
                    "user_id": user_id,
                    "limit": page_size,
                    "offset": offset
                    }
                )

                rows = result.mappings().all()

                logger.error("=" * 100)
                logger.error(f"Search query: {q}, user_id: {user_id}, page: {page}, page_size: {page_size}")
                logger.error(f"Search results count: {len(rows)}")

                db_name = db.execute(text("SELECT current_database()")).scalar()
                logger.error(f"Database used for search: {db_name}")

                logger.error("=" * 100)

                results = []

                seen = set()

                for row in rows:

                    key = (
                        row["message_id"],
                        row["thread_id"]
                    )
                    if key not in seen:
                        seen.add(key)
                        results.append({
                            "message_id": row["message_id"],
                            "thread_id": row["thread_id"]
                        })

                return {
                    "results": results,
                    "pagination": {
                        "page": page,
                        "page_size": page_size,
                        "has_more": len(rows) == page_size
                    }   
                }
            
            except Exception as e:
                logger.error(f"Search failed: {e}", exc_info=True)
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Search Failed"
                )
        
          
        


        # This is added for testing purposes only. This API is currently a Lambda function exposed via AWS API Gateway. 
        # @app.post(
        #     "/feedback",
        #     status_code=status.HTTP_200_OK,
        #     tags=["FEEDBACK"],
        #     summary="Adds a feedback for a message to the table",
        # )
        # async def add_feedback(request: Request, feedback_request: AddFolderRequest, db=Depends(self.current_db.get_gen_db)):
        #     try:
        #         success = self.conversation_db_model_service.add_feedback(
        #             db=db,
        #             email_id=feedback_request.email_id,
        #             question=feedback_request.question,
        #             response=feedback_request.response,
        #             url=feedback_request.url,
        #             tag=feedback_request.tag,
        #             comment=feedback_request.comment,
        #             feedback_type=feedback_request.feedback_type,
        #             message_id=feedback_request.message_id
        #             )
        #         return {"status": "success", "acknowledged": success, "message": f"Successfully added feedback {feedback_request}."}
        #     except Exception as e:
        #         logger.error(f"Error adding feedback {feedback_request}: {e}")
        #         raise HTTPException(status_code=500, detail=str(e))

    