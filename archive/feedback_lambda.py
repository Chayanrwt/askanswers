import os
import json
import uuid
import re
import psycopg2

DB_HOST = os.environ["DB_HOST"]
DB_NAME = os.environ["DB_NAME"]
DB_USER = os.environ["DB_USER"]
DB_PASS = os.environ["DB_PASS"]
DB_PORT = int(os.environ.get("DB_PORT", "5432"))

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS askanswers_feedback (
    email_id       TEXT NOT NULL,
    question       TEXT,
    response       TEXT,
    url            TEXT,
    tag            TEXT,   ---- list of 6-7 tags from UI
    comment        TEXT,   --- user can comment if thumbs down
    feedback_type  TEXT NOT NULL,   -- this is thumbs up or down
    id             UUID PRIMARY KEY,
    time           TIMESTAMPTZ DEFAULT NOW(),
    message_id     TEXT
);
"""

INSERT_SQL = """
INSERT INTO askanswers_feedback (
    email_id,
    question,
    response,
    url,
    tag,
    comment,
    feedback_type,
    id,
    message_id
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
RETURNING id, time;
"""


def get_connection():
    return psycopg2.connect(
        host=DB_HOST,
        database=DB_NAME,
        user=DB_USER,
        password=DB_PASS,
        port=DB_PORT,
        connect_timeout=5,
    )


def extract_body(event):
    """
    Support two cases:
    1) API Gateway proxy: event = { "body": "{...json...}", ... }
    2) Direct invoke / console test: event = {...fields...}
    """
    if "body" in event:
        raw = event["body"]
        if isinstance(raw, str):
            return json.loads(raw or "{}")
        elif isinstance(raw, dict):
            return raw
        else:
            return {}
    # Direct invocation: assume event itself is the body
    return event or {}


def extract_citation_urls(response_text: str):
    """
    Extract URLs from patterns like:
    [[1]](https://princessrd.service-now.com/... " ")
    [[2]](https://... "Some title")

    Returns a list of URLs (may be empty).
    """
    if not response_text:
        return []

    # Match [[number]](https://... "optional title")
    pattern = r'\[\[\d+\]\]\((https?://[^)]+)\)'
    raw_matches = re.findall(pattern, response_text)

    urls = []
    for m in raw_matches:
        # m might contain a title after a space → keep only the URL
        url_only = m.split()[0]
        urls.append(url_only)

    # De-duplicate, keep order
    return list(dict.fromkeys(urls))


def lambda_handler(event, context):
    conn = None
    try:
        body = extract_body(event)

        email_id      = body.get("email_id")
        question      = body.get("question")
        response_text = body.get("response")
        url_from_body = body.get("url")       # optional
        tag           = body.get("tag")       # optional
        comment       = body.get("comment")   # optional
        feedback_type = body.get("feedback_type")  # 'up' or 'down'
        message_id    = body.get("message_id")

        # Try to derive URL from response if not explicitly provided
        citation_urls = extract_citation_urls(response_text)
        url = url_from_body or (citation_urls[0] if citation_urls else None)

        # -------- minimal validation --------
        # url is OPTIONAL now (can be null if there is no citation)
        missing = [
            name for name, value in [
                ("email_id", email_id),
                ("question", question),
                ("response", response_text),
                ("feedback_type", feedback_type),
                ("message_id", message_id),
            ]
            if not value
        ]
        if missing:
            return {
                "statusCode": 400,
                "body": json.dumps({
                    "message": "Missing required fields",
                    "missing": missing,
                })
            }

        feedback_id = str(uuid.uuid4())

        conn = get_connection()
        with conn.cursor() as cur:
            # 1) Ensure table exists (only creates on first run)
            cur.execute(CREATE_TABLE_SQL)

            # 2) Insert feedback row
            cur.execute(
                INSERT_SQL,
                (
                    email_id,
                    question,
                    response_text,
                    url,        # may be None if no citation
                    tag,
                    comment,
                    feedback_type,
                    feedback_id,
                    message_id
                ),
            )
            inserted_id, inserted_time = cur.fetchone()

        conn.commit()

        return {
            "statusCode": 201,
            "body": json.dumps({
                "message": "Feedback stored successfully",
                "id": inserted_id,
                "time": inserted_time.isoformat()
            })
        }

    except Exception as e:
        if conn is not None:
            conn.rollback()
        return {
            "statusCode": 500,
            "body": json.dumps({
                "message": "Error storing feedback",
                "error": str(e)
            })
        }
    finally:
        if conn is not None:
            conn.close()
