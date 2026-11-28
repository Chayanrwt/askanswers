from passlib.context import CryptContext
from common.logger import logger
import json
from typing import Union

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def get_password_hash(password: str):
    return pwd_context.hash(password)


def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)

def parse_json(response: Union[str, dict]):
    try:
        logger.info(f"Parsing JSON response: {response}")

        if isinstance(response, dict):
            return response
        # Strip markdown code blocks if present
        response = response.strip()
        if response.startswith("```json"):
            response = response[7:]
        elif response.startswith("```"):
            response = response[3:]
        
        if response.endswith("```"):
            response = response[:-3]
        
        response = response.strip()
        
        # Replace Python-style booleans with JSON-style ones
        response = response.replace(": True", ": true").replace(": False", ": false")
        response = response.replace(":True", ":true").replace(":False", ":false")
        
        # Try to fix truncated JSON if it ends with a value but missing a closing brace
        if response.startswith("{") and not response.endswith("}"):
            response += "}"
        
        response_json = json.loads(response)
    except Exception as e:
        logger.error(f"Error parsing JSON response: {e}")
        return None
    return response_json