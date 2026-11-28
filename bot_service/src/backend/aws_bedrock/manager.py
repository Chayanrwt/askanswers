import boto3
import json
import re
import time
from datetime import datetime, timezone
from common.configuration import Configuration
from common.logger import logger


class PromptCache:
    """In-memory TTL-based cache for Bedrock prompt templates."""

    def __init__(self, ttl_seconds: int = 300):
        self._cache: dict = {}
        self._ttl_seconds = ttl_seconds

    def get(self, prompt_id: str):
        """Return cached prompt text if within TTL, else None."""
        entry = self._cache.get(prompt_id)
        if entry is None:
            return None
        if (time.time() - entry["fetched_at"]) > self._ttl_seconds:
            return None  # Expired
        return entry["text"]

    def get_stale(self, prompt_id: str):
        """Return cached prompt text regardless of TTL (fallback)."""
        entry = self._cache.get(prompt_id)
        if entry is None:
            return None
        return entry["text"]

    def set(self, prompt_id: str, text: str):
        """Store prompt text with current timestamp."""
        self._cache[prompt_id] = {"text": text, "fetched_at": time.time()}


class AWSBedrockServiceManager:
    """Implements the AWS Bedrock service manager"""

    def __init__(
        self,
        config: Configuration,
    ) -> None:
        self.config = config

        # Initialize prompt cache with configured TTL
        cache_ttl = config.configuration().optimization_configuration.prompt_cache_ttl_seconds
        self._prompt_cache = PromptCache(ttl_seconds=cache_ttl)

        # 'bedrock-runtime' client for model inference
        self.bedrock_runtime_client = boto3.client(
            'bedrock-runtime',
            region_name=str(self.config.configuration().aws_configuration.aws_region)
        )

        # 'bedrock-agent' client for agent operations (if needed)
        self.bedrock_agent_client = boto3.client(
            'bedrock-agent',
            region_name=str(self.config.configuration().aws_configuration.aws_region)
        )

        # 'bedrock-agent-runtime' client for knowledge base retrieval
        self.bedrock_agent_runtime_client = boto3.client(
            'bedrock-agent-runtime',
            region_name=str(self.config.configuration().aws_configuration.aws_region)
        )
    
    async def get_compiled_prompt(self, prompt_id: str, **kwargs):
        """Fetch prompt template with caching. Returns compiled prompt text."""
        logger.info("Getting prompt from cache or Bedrock Prompt Management..")

        # Check cache first
        cached_text = self._prompt_cache.get(prompt_id)
        if cached_text is not None:
            logger.info(f"[PROMPT_CACHE HIT] prompt_id={prompt_id}")
            prompt_text = cached_text
        else:
            logger.info(f"[PROMPT_CACHE MISS] prompt_id={prompt_id}, fetching from Bedrock")
            try:
                response = self.bedrock_agent_client.get_prompt(
                    promptIdentifier=prompt_id
                )
                prompt_text = response["variants"][0]["templateConfiguration"]["text"]["text"]
                self._prompt_cache.set(prompt_id, prompt_text)
                logger.info("Retrieved prompt ID: %s. Name: %s", prompt_id, response['name'])
            except Exception as e:
                # Fallback to stale cache if available
                stale_text = self._prompt_cache.get_stale(prompt_id)
                if stale_text is not None:
                    logger.warning(f"[PROMPT_CACHE STALE FALLBACK] prompt_id={prompt_id}, error={e}")
                    prompt_text = stale_text
                else:
                    logger.error(f"[PROMPT_CACHE] No cached value and fetch failed: {e}")
                    raise

        # Compile template with kwargs
        for key, value in kwargs.items():
            placeholder = f"{{{{{key}}}}}"
            if placeholder in prompt_text:
                prompt_text = prompt_text.replace(placeholder, str(value))
            else:
                logger.warning(f"[PROMPT] Missing placeholder: {key}")

        return prompt_text


    async def completion(self, messages: str | list, model_id: str, prompt_id: str = "", **kwargs):
        """Execute bedrock completion call with full observability logging."""
        logger.info("Executing Bedrock Completion Call..")
        
        if isinstance(messages, str):
            prompt_text_for_log = messages
            messages = [{"role": "user", "content": [{"text": messages}]}]
        else:
            # Extract text from messages structure for logging
            prompt_text_for_log = json.dumps(messages, default=str)[:5000]

        call_start = time.time()
        try:
            response = self.bedrock_runtime_client.converse(
                modelId=model_id,
                messages=messages,
                inferenceConfig={
                    "maxTokens": kwargs.get("maxTokens", 2000),
                },
                **{k: v for k, v in kwargs.items() if k != "maxTokens"}
            )

            latency_seconds = round(time.time() - call_start, 4)
            response_text = response['output']['message']['content'][0]['text']

            # Extract token usage from response metadata
            usage = response.get('usage', {})
            input_tokens = usage.get('inputTokens', 0)
            output_tokens = usage.get('outputTokens', 0)

            # Structured observability log
            llm_log_entry = {
                "event": "llm_call",
                "model_id": model_id,
                "prompt_id": prompt_id,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "latency_seconds": latency_seconds,
                "prompt_text": prompt_text_for_log,
                "response_text": response_text,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "status": "success"
            }
            logger.info(f"[LLM_OBSERVABILITY] {json.dumps(llm_log_entry, default=str)}")

            return response_text

        except Exception as e:
            latency_seconds = round(time.time() - call_start, 4)
            llm_log_entry = {
                "event": "llm_call",
                "model_id": model_id,
                "prompt_id": prompt_id,
                "input_tokens": 0,
                "output_tokens": 0,
                "latency_seconds": latency_seconds,
                "prompt_text": prompt_text_for_log,
                "response_text": "",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "status": "error",
                "error": str(e)
            }
            logger.error(f"[LLM_OBSERVABILITY] {json.dumps(llm_log_entry, default=str)}")
            raise

    async def stream_completion(self, messages: str | list, model_id: str, **kwargs):
    
        logger.info("Executing Bedrock Streaming Call..")

        if isinstance(messages, str):
            messages = [{"role": "user", "content": [{"text": messages}]}]

        response = self.bedrock_runtime_client.converse_stream(
            modelId=model_id,
            messages=messages,
            inferenceConfig={
                "maxTokens": kwargs.get("maxTokens", 2000),
                "temperature": kwargs.get("temperature", 0.0),
            },
        )

        stream = response.get("stream")

        try:
            for event in stream:
                if "contentBlockDelta" in event:
                    delta = event["contentBlockDelta"]["delta"]
                    text = delta.get("text", "")
                    if text:
                        yield text
        except Exception as e:
            logger.error(f"Streaming error: {str(e)}")
        # Do not raise; upstream will emit SSE error
            return


    async def search_knowledge_base(self, query, kb_id: str):
        """Execute search queries in parallel and return combined results"""
        logger.info("Getting search results from knowledge base: %s for query: %s", kb_id, query)
        response = self.bedrock_agent_runtime_client.retrieve(
            knowledgeBaseId=kb_id,
            retrievalConfiguration={
                'vectorSearchConfiguration': {
                    'numberOfResults': 30,
                    'overrideSearchType': 'HYBRID',
                }
            },
            retrievalQuery={
                'text': query
            }
        )
        logger.info(f"Retrieved search results from knowledge base: {kb_id} for query: {query}.")

        results = []
        if 'retrievalResults' in response:
            for result in response['retrievalResults']:
                results.append({
                    'page_content': result.get('content', {}).get('text', ''),
                    's3_location': result.get('location', {}).get('s3Location', {}).get('uri', ''),
                    'title': result.get('metadata', {}).get('article_title', ''),
                    'permalink': result.get('metadata', {}).get('permalink', ''),
                    'score': result.get('score', 0.0),
                    'metadata': result.get('metadata', {})
                })
                
        logger.info(f"Retrieved {len(results)} search results from knowledge base: {kb_id}")
        return results
    

    async def retrieve_and_generate(
            self,
            query: str,
            kb_id: str,
            model_arn: str,
            prompt_template: str,
        ):
            """
            AWS Bedrock RetrieveAndGenerate
            """

            logger.info("[RAG_V2] Executing RetrieveAndGenerate")

            try:

                if not prompt_template:
                    prompt_template = ""

                if "$search_results$" not in prompt_template:

                    logger.warning(
                        "[RAG_V2] Injecting mandatory"
                       " $search_results$ placeholder into prompt template"
                        )

                    prompt_template = (
                        prompt_template.strip() 
                        + "\n\n$search_results$"
                    )

                logger.info(
                    f"[RAG_V2_PROMPT_SAMPLE]"
                    f"{prompt_template[:500]}"
                )

                response = self.bedrock_agent_runtime_client.retrieve_and_generate(
                    input={
                        "text": query
                    },
                    retrieveAndGenerateConfiguration={
                        "type": "KNOWLEDGE_BASE",
                        "knowledgeBaseConfiguration": {
                            "knowledgeBaseId": kb_id,
                            "modelArn": model_arn,

                            "retrievalConfiguration": {
                                "vectorSearchConfiguration": {
                                    "numberOfResults": 30,
                                    "overrideSearchType": "HYBRID"
                                }
                            },

                            "orchestrationConfiguration": {
                                "queryTransformationConfiguration": {
                                    "type": "QUERY_DECOMPOSITION",
                                }
                            },

                            "generationConfiguration": {
                                "promptTemplate":{
                                    "textPromptTemplate": prompt_template
                                },                       
                                "inferenceConfig": {
                                    "textInferenceConfig": {
                                        "maxTokens": 2000,
                                        "temperature": 0.0
                                    }
                                }
                            }
                        }                        
                    },
                )

                logger.info("[RAG_V2] RetrieveAndGenerate Success")                  

                return response

            except Exception as e:
                logger.error(f"[RAG_V2] RetrieveAndGenerate Failed: {str(e)}")
                raise


    async def cohere_rerank(self, query: str, chunks: list):
        """
        Rerank Bedrock KB retrieval results using Cohere Rerank v3.5
        """

        if not chunks:
            return []

        try:
            client = self.aws_bedrock_manager.bedrock_runtime_client

            documents = [
                c.get("page_content", "")
                for c in chunks
                if c.get("page_content")
            ]

            body = {
                "query": query,
                "documents": documents,
                "top_n": min(15, len(documents))
            }

            response = client.invoke_model(
                modelId="cohere.rerank-v3-5:0",
                body=json.dumps(body),
                contentType="application/json",
                accept="application/json"
            )

            response_body = json.loads(response["body"].read())

            reranked_results = response_body.get("results", [])

            logger.info(
                f"[COHERE_RERANK] Top Results: "
                f"{[(chunks[r['index']].get('metadata', {}).get('article_title'), round(r['relevance_score'], 4)) for r in reranked_results[:5]]}"
            )

            reranked_chunks = []

            for r in reranked_results:
                idx = r.get("index")
                relevance_score = r.get("relevance_score")

                if idx is None or idx >= len(chunks):
                    logger.warning(f"[COHERE_RERANK] Invalid index in rerank results: {idx}")
                    continue

                chunk = chunks[idx]
                chunk["rerank_score"] = relevance_score

                reranked_chunks.append(chunk)

            return reranked_chunks

        except Exception as e:
            logger.error(f"[COHERE_RERANK] Failed: {str(e)}")

            # fallback to original Bedrock ordering
            return sorted(
                chunks,
                key=lambda x: x.get("score", 0),
                reverse=True
            )
