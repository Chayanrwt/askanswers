from enum import Enum
import os

from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict
from typing import Optional

class ExtendedEnum(Enum):

    @classmethod
    def list(cls):
        return list(map(lambda c: c.value, cls))


class BaseModel(PydanticBaseModel):
    """Base model for all data models"""

    model_config = ConfigDict(
        populate_by_name=True,
        validate_assignment=True,
        arbitrary_types_allowed=True,
        protected_namespaces=(),
    )


class ServerConfiguration(BaseModel):
    """Represents the server configuration"""

    host: str
    port: str


class PostgreSQLConfiguration(BaseModel):
    """Represents the PostgreSQL configuration"""

    host: str
    port: int
    username: str
    password: str
    db: str


class AWSConfiguration(BaseModel):
    """Represents the AWS configuration"""

    aws_access_key_id: Optional[str] = None      # ← CHANGE
    aws_secret_access_key: Optional[str] = None  # ← CHANGE
    aws_region: str
    gatekeeper_prompt_arn: str
    summarizer_prompt_arn: str
    gatekeeper_model_arn: str
    summarizer_model_arn: str


class UserRoleKnowledgeBase(BaseModel):
    """Represents the server configuration"""

    customers: str
    reservation: str
    onesource: str
    poweruser: str


class OptimizationConfiguration(BaseModel):
    """Represents optimization tuning parameters"""

    prompt_cache_ttl_seconds: int = 300
    kb_score_threshold: float = 0.25
    kb_max_results: int = 15


class Configuration(BaseModel):
    """Represents the configuration"""

    application_name: str
    aws_configuration: AWSConfiguration
    knowledge_base_id: UserRoleKnowledgeBase
    server_configuration: ServerConfiguration
    postgresql_configuration: PostgreSQLConfiguration
    optimization_configuration: OptimizationConfiguration = OptimizationConfiguration()


class LLMProvider(ExtendedEnum):
    "Represents provider"
    openai: str = "openai"
    bedrock: str = "bedrock"
    azure_openai: str = "azure_openai"
    perplexity_ai: str = "perplexity_ai"
    anthropic_ai: str = "anthropic_ai"
    gemini_ai: str = "gemini_ai"
    lite_llm: str = "lite_llm"


class BedrockModelMapping(ExtendedEnum):
    """Represents model name to model ID mapping"""

    Claude_Sonnet_4_6 = os.environ.get("BEDROCK_SUMMARIZER_MODEL_ARN") 
    Claude_Haiku_3_5 = os.environ.get("BEDROCK_GATEKEEPER_MODEL_ARN")


class BedrockPrompt(ExtendedEnum):
    "Represents provider"
    gatekeeper: str = os.environ.get("BEDROCK_GATEKEEPER_PROMPT_ARN") 
    gatekeeper_with_context: str = os.environ.get("BEDROCK_GATEKEEPER_WITH_CONTEXT_PROMPT_ARN") 
    summarizer: str = os.environ.get("BEDROCK_SUMMARIZER_PROMPT_ARN") 


class DatabaseType(ExtendedEnum):
    "Represents different database types"
    postgresql: str = "postgresql"
    mysql: str = "mysql"
