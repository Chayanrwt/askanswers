from argparse import ArgumentParser
from dotenv import load_dotenv
import uvicorn

# Parse command line arguments
parser = ArgumentParser(description="Runs the BOT service")
parser.add_argument("-e", "--env", help="Path to .env file", default="etc/.env")
args = parser.parse_args()
load_dotenv(args.env)

# from conversation.controller import app as ConversationRouter
from aws_bedrock.manager import AWSBedrockServiceManager
from conversation.controller import ConversationRestController
from conversation.db_model import ConversationModelService
from conversation.manager import ConversationServiceManager
from database.manager import DatabaseServiceManager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from health.controller import HealthRestController

# from health.controller import app as HealthRouter
from health.manager import HealthServiceManager

from common.configuration import Configuration
from common.logger import logger

# Set up configuration
config = Configuration()
config_env = config.configuration()

# Initialize service managers
database_service_manager = DatabaseServiceManager(config)
health_service_manager = HealthServiceManager()
aws_bedrock_manager = AWSBedrockServiceManager(config)

# Initialise app router
app_router = APIRouter()

# Set up controllers
health_rest_controller = HealthRestController(health_service_manager).prepare(app_router)

conversation_db_model_service = ConversationModelService(database_service_manager)

conversation_service_manager = ConversationServiceManager(
    config=config,
    aws_bedrock_manager=aws_bedrock_manager,
    conversation_model_service=conversation_db_model_service,
)

conversation_rest_controller = ConversationRestController(
    config=config,
    conversation_service_manager=conversation_service_manager,
    database_manager=database_service_manager,
    conversation_model_service=conversation_db_model_service,
).prepare(app_router)


app = FastAPI(
    root_path="/askanswers-be",
    docs_url="/docs",
)
# app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(
    app_router,
    prefix="/api/v1",
)


if __name__ == "__main__":
    uvicorn.run(
        "main:app", 
        host=config_env.server_configuration.host, 
        timeout_keep_alive=600, 
        port=int(config_env.server_configuration.port), 
        reload=True, 
        workers=4
    )
