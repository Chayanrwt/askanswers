"""Implements the default configuration"""

import configparser
import os

from common.data_model import Configuration as ConfigurationModel

ENABLE_TIMINGS = os.environ.get("ENABLE_TIMINGS", "true").lower() == "true"


class Configuration:
    """Represents the default configuration"""

    def __init__(self):
        config_obj = {
            "application_name": os.environ.get("APPLICATION_NAME", "bot_service"),
            "logger_configuration": {"log_level": os.environ.get("LOG_LEVEL")},
            "aws_configuration": {
                #"aws_access_key_id": os.environ.get("AWS_ACCESS_KEY_ID"),
                #"aws_secret_access_key": os.environ.get("AWS_SECRET_ACCESS_KEY"),
                "aws_region": os.environ.get("AWS_REGION_NAME"),
                "gatekeeper_prompt_arn": os.environ.get("BEDROCK_GATEKEEPER_PROMPT_ARN"),
                "summarizer_prompt_arn": os.environ.get("BEDROCK_SUMMARIZER_PROMPT_ARN"),
                "gatekeeper_model_arn": os.environ.get("BEDROCK_GATEKEEPER_MODEL_ARN"),
                "summarizer_model_arn": os.environ.get("BEDROCK_SUMMARIZER_MODEL_ARN")
            },
            "server_configuration": {
                "host": os.environ.get("HOST"),  # nosec
                "port": os.environ.get("PORT"),  # nosec
            },
            "postgresql_configuration": {
                "host": os.environ.get("POSTGRES_HOST"),
                "port": int(os.environ.get("POSTGRES_PORT")),
                "username": os.environ.get("POSTGRES_USERNAME"),
                "password": os.environ.get("POSTGRES_PASSWRD"),
                "db": os.environ.get("POSTGRES_DB"),
            },
            "knowledge_base_id": {
                "customers": os.getenv("CUSTOMERS_KB_ID"),
                "reservation": os.getenv("RESERVATION_KB_ID"),
                "onesource": os.getenv("ONESOURCE_KB_ID"),
                "poweruser": os.getenv("CUSTOMERS_KB_ID")
            },
            "optimization_configuration": {
                "prompt_cache_ttl_seconds": int(os.getenv("PROMPT_CACHE_TTL_SECONDS", "300")),
                "kb_score_threshold": float(os.getenv("KB_SCORE_THRESHOLD", "0.25")),
                "kb_max_results": int(os.getenv("KB_MAX_RESULTS", "15")),
            },
        }
        self._configuration = ConfigurationModel.model_validate(config_obj)
        self._config = configparser.ConfigParser()  # Read the config.ini file
        
    def configuration(self):
        """Returns the configuration"""
        return self._configuration
