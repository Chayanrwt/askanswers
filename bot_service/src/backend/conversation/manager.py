import asyncio
import re
import ast
import json
import hashlib

from datetime import datetime
from time import perf_counter
from typing import List

from common.configuration import Configuration
from common.utils import parse_json
from common.data_model import (
    BedrockModelMapping,
    BedrockPrompt,
)
from aws_bedrock.manager import AWSBedrockServiceManager
from common.logger import logger
from conversation.db_model import ConversationModelService
from conversation.models.request import ConversationRequest
from conversation.models.response import (
    ConversationResponse,
)
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from sqlalchemy.orm import Session

class ConversationServiceManager:
    """Implements the conversation service manager"""

    def __init__(
        self,
        config: Configuration,
        aws_bedrock_manager: AWSBedrockServiceManager,
        conversation_model_service: ConversationModelService,
    ) -> None:
        self.config = config
        self.aws_bedrock_manager = aws_bedrock_manager
        self.conversation_db_model_service = conversation_model_service


    def _build_sources(self, search_results: list[dict]) -> List[str]:
        """
        Build sources list from the scored results
        """
        sources: List[str] = []
        for search_result in search_results:
            
            title = search_result.get("title")
            permalink = search_result.get("permalink")

            s3_location = search_result.get("s3_location")
            # Example s3_location = s3://askanswers-customers/KB0065499/KB0065499_table_2.xlsx
            s3_location = s3_location.split("/")
            kb_number = s3_location[-2]

            if title and permalink:
                source = f"[{title}]({permalink})"

            elif not title and not permalink:                
                # In this case, extract KB Number from s3_location
                source = f"KB Number: {kb_number}"

            elif not title and permalink:
                source = f"Source Link: {permalink}"

            elif title and not permalink:
                source = f"{title}(KB Number: {kb_number})"
            
            if source not in sources:
                sources.append(source)
                
            final_sources = ""
            for idx, source in enumerate(sources):
                final_sources += f"{idx + 1}. {source}\n"

        return final_sources
       

    def filter_search_results(self, search_results: list[dict]) -> list[dict]:
        """
        Filter KB search results by relevance score threshold and cap at max results.
        
        Applies configurable score threshold and max result count.
        Falls back to top-N by score if all results are below threshold.
        
        Args:
            search_results: List of search result dicts with 'score' field
            
        Returns:
            Filtered list of search results
        """
        if not search_results:
            return []

        opt_config = self.config.configuration().optimization_configuration
        score_threshold = opt_config.kb_score_threshold
        max_results = opt_config.kb_max_results

        original_count = len(search_results)

        # Filter by score threshold
        filtered = [r for r in search_results if float(r.get("score", 0.0)) >= score_threshold]

        # Fallback: if all filtered out, take top-N by score regardless
        if not filtered:
            logger.warning(
                f"[KB_FILTER] All {original_count} results below threshold {score_threshold}. "
                f"Falling back to top {max_results} by score."
            )
            filtered = sorted(search_results, key=lambda x: float(x.get("score", 0.0)), reverse=True)[:max_results]
        else:
            # Sort by score descending and cap at max
            filtered = sorted(filtered, key=lambda x: float(x.get("score", 0.0)), reverse=True)[:max_results]

        logger.info(
            f"[KB_FILTER] Results: {original_count} → {len(filtered)} "
            f"(threshold={score_threshold}, max={max_results})"
        )
        return filtered


    def compute_source_similarity(self, response: str, search_results: list) -> list:
        """
        Compute cosine similarity between the LLM response and each search result's page_content.
        Uses TF-IDF vectorization to determine which search results were most likely used
        in generating the response.

        Args:
            response: The final LLM-generated response text.
            search_results: List of search result dicts, each containing at least 'page_content'.

        Returns:
            List of search result dicts with an added 'similarity_score' field (0.0 to 1.0),
            sorted by similarity_score descending.
        """

        if not search_results or not response:
            return []

        page_contents = [result.get("page_content", "") for result in search_results]

        # Build corpus: first element is the response, rest are the search result chunks
        corpus = [response] + page_contents

        vectorizer = TfidfVectorizer(stop_words="english")
        tfidf_matrix = vectorizer.fit_transform(corpus)

        # Compute cosine similarity between the response (index 0) and each chunk
        similarities = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:]).flatten()

        scored_results = []
        for i, result in enumerate(search_results):
            sim_score = round(float(similarities[i]), 4)
            retrieval_score = float(result.get("score", 0.0))
            weighted = round((retrieval_score + sim_score) / 2, 4)
            scored_result = {
                **result,
                "similarity_score": sim_score,
                "weighted_score": weighted,
            }
            scored_results.append(scored_result)

        # Sort by weighted_score descending and return top 5
        scored_results.sort(key=lambda x: x["weighted_score"], reverse=True)

        return scored_results[:5]


    async def get_concurrent_search_results(self, kb_id: str, search_questions: List[str]):
        """Execute search queries in parallel and return combined results"""
        logger.info("Getting search results..")

        if isinstance(search_questions, str):
            search_questions = [search_questions]

        search_questions = [
            q.strip()
            for q in search_questions
            if q and q.strip()
        ]

        search_tasks = []
                    
        for question in search_questions:
            if question.strip():
                search_tasks.append(
                    self.aws_bedrock_manager.search_knowledge_base(
                        query=question,
                        kb_id=kb_id
                    )
                )

        if not search_tasks:
            return []

        results = await asyncio.gather(*search_tasks)
        return [item for sublist in results for item in sublist]

    
    async def converse(self, conversation_request: ConversationRequest, db: Session) -> ConversationResponse:

        request_created_at = datetime.now()

        logger.info(f"[QUERY_V2] {conversation_request.query}")

        # FR-3: Single DB transaction for thread + message creation
        if not conversation_request.thread_id:
            thread = self.conversation_db_model_service.add_thread(db=db, user_id=conversation_request.user_id, title="", meta_data={})
            message = self.conversation_db_model_service.add_message(db=db, input=conversation_request.query, output="", thread_id=thread.id)
        else:
            message = self.conversation_db_model_service.add_message(db=db, input=conversation_request.query, output="", thread_id=conversation_request.thread_id)

        # Gatekeeper
        gatekeeper_response = await self.gatekeeper(query=conversation_request.query)

        logger.info(f"[GATEKEEPER] {gatekeeper_response}")

        if not gatekeeper_response.get("retrieval"):
            logger.warning("[GATEKEEPER] Retrieval=False, Returning clarification question")
            # Update title in background for new threads
            if not conversation_request.thread_id:
                self.conversation_db_model_service.update_thread(db=db, thread_id=message.thread_id, title=gatekeeper_response.get("title"), meta_data={})
            current_time = datetime.now()
            self.conversation_db_model_service.update_message_output(db=db, message_id=message.id, output=gatekeeper_response.get("clarification_question"), meta_data={"chunks": [], "resolved": False, "is_follow_up": False}, updated_at=current_time)
            return ConversationResponse(content=gatekeeper_response.get("clarification_question"), thread_id=message.thread_id, message_id=message.id, meta_data={"chunks": []}, created_at=request_created_at, response_time=current_time)

        # FR-2: Parallel operations — KB search + title update run concurrently
        logger.info("Gatekeeper response is valid, fetching context in parallel..")

        kb_search_task = self.get_concurrent_search_results(
            kb_id=getattr(self.config.configuration().knowledge_base_id, conversation_request.role.value, None),
            search_questions=[gatekeeper_response.get("search_questions")[0]]
        )
        title_update_task = self._update_thread_title(
            db=db,
            thread_id=message.thread_id,
            title=gatekeeper_response.get("title"),
            should_update=not conversation_request.thread_id,
        )

        search_results, _ = await asyncio.gather(kb_search_task, title_update_task)

        # Deduplication (existing logic)
        full_context_with_metadata = []
        for search_result in search_results:
            if (not any(context.get("page_content") == search_result.get("page_content") for context in full_context_with_metadata)) \
                and (".json" not in search_result.get("s3_location", "")) \
                and (len(search_result.get("page_content")) >= 40):
                full_context_with_metadata.append(search_result)

        # FR-5: Filter by relevance score threshold
        full_context_with_metadata = self.filter_search_results(full_context_with_metadata)

        logger.info(f"Retrieved and filtered search results: {len(full_context_with_metadata)}")

        # Getting only the chunk text (to be passed to the LLM) from filtered results
        chunk_raw_texts = ""

        for idx, chunk_result in enumerate(full_context_with_metadata):
            if chunk_result.get("page_content"):
                chunk_raw_texts += f"[{idx}] {chunk_result.get('page_content')}\n\n"

        summerize_prompt = await self.aws_bedrock_manager.get_compiled_prompt(
            BedrockPrompt.summarizer.value,
            context=chunk_raw_texts,
            query=conversation_request.query,
        )
        logger.info("Initiating completion call..")
        llm_response_start_time = perf_counter()
        llm_response = await self.aws_bedrock_manager.completion(
            messages=summerize_prompt,
            model_id=BedrockModelMapping.Claude_Sonnet_4_6.value,
            prompt_id=BedrockPrompt.summarizer.value,
        )
        llm_response_end_time = perf_counter()
        logger.info(f"LLM Non-Streaming response fetched in {llm_response_end_time - llm_response_start_time} seconds")

        # Compute similarity scores to identify which search results were actually used
        scored_results = self.compute_source_similarity(llm_response, full_context_with_metadata)
        selected_sources = self._build_sources(search_results=scored_results)        
        final_llm_response = f"{llm_response}\n\n## Sources\n{selected_sources}"

        current_time = datetime.now()

        return ConversationResponse(
            content=final_llm_response,
            thread_id=message.thread_id,
            message_id=message.id,
            meta_data={"chunks": full_context_with_metadata},
            follow_up_question="",
            created_at=request_created_at,
            response_time=current_time,
        )
 

    async def _update_thread_title(self, db: Session, thread_id: int, title: str, should_update: bool):
        """Update thread title. Used in parallel with KB search (fire-and-forget)."""
        try:
            if should_update:
                self.conversation_db_model_service.update_thread(db=db, thread_id=thread_id, title=title, meta_data={})
        except Exception as e:
            logger.error(f"[PARALLEL] Title update failed (non-critical): {e}")

    def persist_message_output(self, message_id: int, output: str, meta_data: dict, updated_at):
        """Persist message output to DB. Called as a background task after response is sent."""
        bg_db = None
        try:
            bg_db = self.conversation_db_model_service.database_manager.postgres_db_service().get_db_session()
            self.conversation_db_model_service.update_message_output(
                db=bg_db,
                message_id=message_id,
                output=output,
                meta_data=meta_data,
                updated_at=updated_at,
            )
            bg_db.commit()
            logger.info(f"[BACKGROUND] Message {message_id} output persisted successfully")
        except Exception as e:
            logger.error(f"[BACKGROUND] Failed to persist message {message_id} output: {e}")
            if bg_db:
                bg_db.rollback()
        finally:
            if bg_db:
                bg_db.close()


    async def gatekeeper(self, query: str) -> dict:
        """Decides whether to use RAG or not"""

        gatekeeper_prompt = BedrockPrompt.gatekeeper.value

        logger.info(f"Fetched gatekeeper prompt")
        gatekeeper_prompt = await self.aws_bedrock_manager.get_compiled_prompt(gatekeeper_prompt, query=query)

        logger.info("Fetching gatekeeper response..")
        gatekeeper_start_time = perf_counter()
        response = await self.aws_bedrock_manager.completion(
            messages=gatekeeper_prompt,
            model_id=BedrockModelMapping.Claude_Haiku_3_5.value,
            prompt_id=BedrockPrompt.gatekeeper.value,
        )

        gatekeeper_end_time = perf_counter()
        logger.info(f"Gatekeeper response fetched in {gatekeeper_end_time - gatekeeper_start_time} seconds")

        try:
            response_json = parse_json(response)
        except Exception as e:
            logger.critical(f"Unable to parse Gatekeeper response as json: {str(response)}, returning query as search question")
            return {"retrieval": False, "search_questions": [query], "clarification_question": "I'm sorry, something went wrong. Please try again.", "title": query[:50]}

        if response_json is None:
            logger.error(f"Gatekeeper response is None: {str(response)}, returning query as search question")
            return {"retrieval": False, "search_questions": [query], "clarification_question": "I'm sorry, something went wrong. Please try again.", "title": query[:50]}

        if (
            ("retrieval" not in response_json)
            and ("search_questions" not in response_json)
            and ("clarification_question" not in response_json)
            and ("title" not in response_json)
            ):
            logger.error(f"Gatekeeper response is not valid: {str(response_json)}, returning query as search question")
            return {"retrieval": False, "search_questions": [query], "clarification_question": "I'm sorry, something went wrong. Please try again.", "title": query[:50]}

        if "retrieval" not in response_json:
            response_json["retrieval"] = False
        if "search_questions" not in response_json:
            response_json["search_questions"] = [query]            
        if "clarification_question" not in response_json:
            response_json["clarification_question"] = "I'm sorry, something went wrong. Please try again."
        if "title" not in response_json:
            response_json["title"] = query[:50]
        
        return response_json


    async def update_thread(self, db: Session, thread_id: int, meta_data: dict = {}, title: str = "", folder_id: str | int = 0, user_id: str = ""):
        """
        Update a thread with new metadata and/or title and/or folder_id.
        
        Args:
            db: Database session
            thread_id: Thread ID
            meta_data: Optional dictionary of metadata to update/merge
            title: Optional new title for the thread
            folder_id: Optional folder ID to update the thread in
            user_id: User ID
        """
        thread = self.conversation_db_model_service.update_thread(db=db, thread_id=thread_id, meta_data=meta_data, title=title)

        if folder_id:
            self.add_thread_to_folder(db=db, folder_id=folder_id, thread_id=thread_id, user_id=user_id)

        if thread:
            return thread
    
    # Folder Management Methods
    def create_folder(self, db: Session, folder_name: str, user_id: str):
        """
        Create a new folder if one with the same name doesn't already exist.
        
        Args:
            db: Database session
            folder_name: Folder name
            user_id: User ID
            
        Returns:
            Folder object
            
        Raises:
            ValueError: If folder with same name already exists
        """
        # Check if folder with same name already exists for this user
        existing_folders = self.conversation_db_model_service.get_folders(db=db, user_id=user_id)
        for folder in existing_folders:
            if folder.name == folder_name:
                raise ValueError(f"Folder with name '{folder_name}' already exists")
        
        return self.conversation_db_model_service.add_folder(db=db, name=folder_name, user_id=user_id)

    def add_thread_to_folder(self, db: Session, folder_id: int, thread_id: int, user_id: str):
        """
        Add a thread to a folder's thread list.
        
        Args:
            db: Database session
            folder_id: Folder ID
            thread_id: Thread ID to add
            user_id: User ID (for validation)
            
        Returns:
            Updated Folder object
            
        Raises:
            ValueError: If folder not found or thread already in folder
        """
        folder = self.conversation_db_model_service.get_folder_by_id(db=db, folder_id=folder_id)
        if not folder:
            raise ValueError(f"Folder with ID {folder_id} not found")
        
        if folder.user_id != user_id:
            raise ValueError("Unauthorized: Folder does not belong to this user")
        
        # Parse threads list
        threads_list = ast.literal_eval(folder.threads) if folder.threads else []
        
        # Check if thread already in folder
        if thread_id in threads_list:
            raise ValueError(f"Thread {thread_id} is already in this folder")
        
        # Add thread to list
        threads_list.append(thread_id)
        
        # Update folder
        return self.conversation_db_model_service.update_folder(
            db=db, 
            folder_id=folder_id, 
            threads=str(threads_list)
        )

    def remove_thread_from_folder(self, db: Session, folder_id: int, thread_id: int):
        """
        Remove a thread from a folder's thread list.
        
        Args:
            db: Database session
            folder_id: Folder ID
            thread_id: Thread ID to remove
            
        Returns:
            Updated Folder object
            
        Raises:
            ValueError: If folder not found or thread not in folder
        """
        folder = self.conversation_db_model_service.get_folder_by_id(db=db, folder_id=folder_id)
        if not folder:
            raise ValueError(f"Folder with ID {folder_id} not found")
        
        # Parse threads list
        threads_list = ast.literal_eval(folder.threads) if folder.threads else []
        
        # Check if thread in folder
        if thread_id not in threads_list:
            raise ValueError(f"Thread {thread_id} is not in this folder")
        
        # Remove thread from list
        threads_list.remove(thread_id)
        
        # Update folder
        return self.conversation_db_model_service.update_folder(
            db=db, 
            folder_id=folder_id, 
            threads=str(threads_list)
        )

    def delete_folder(self, db: Session, folder_id: int) -> bool:
        """
        Delete a folder by ID.
        
        Args:
            db: Database session
            folder_id: Folder ID
            
        Returns:
            True if deleted successfully
        """
        return self.conversation_db_model_service.delete_folder(db=db, folder_id=folder_id)

    def update_folder_name(self, db: Session, folder_id: int, name: str):
        """
        Update folder name.
        
        Args:
            db: Database session
            folder_id: Folder ID
            name: New folder name
            
        Returns:
            Updated Folder object
            
        Raises:
            ValueError: If folder not found
        """
        folder = self.conversation_db_model_service.update_folder(
            db=db, 
            folder_id=folder_id, 
            name=name
        )
        if not folder:
            raise ValueError(f"Folder with ID {folder_id} not found")
        return folder

    def bulk_delete(self, db: Session, bulk_delete_type: str, user_id: int | str):
        """
        Bulk delete all threads or folders for a user.
        
        Args:
            db: Database session
            bulk_delete_type: Type of bulk delete (threads or folders)
            user_id: User ID
        """
        if bulk_delete_type == "threads":
            return self.conversation_db_model_service.bulk_delete_threads(db=db, user_id=user_id)
        elif bulk_delete_type == "folders":
            return self.conversation_db_model_service.bulk_delete_folders(db=db, user_id=user_id)
        else:
            raise ValueError(f"Invalid bulk delete type: {bulk_delete_type}")

    def delete_thread(self, db: Session, thread_id: int, user_id: int) -> bool:
        """Deletes a thread entry"""
        logger.info("ConversationServiceManager.delete_thread")

        result = self.conversation_db_model_service.delete_thread(db=db, thread_id=thread_id, user_id=user_id)

        if not result:
            raise ValueError("Thread not found ")
        
        logger.info(f"Removing thread_id: {thread_id} from all folders for user: {user_id}")
        self.conversation_db_model_service.delete_thread_from_all_folders(db=db, thread_id=thread_id, user_id=user_id)
        return result