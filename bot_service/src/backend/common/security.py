import re

from fastapi import HTTPException, status
 
# Allow safe, user-friendly names

FOLDER_NAME_REGEX = re.compile(r"^[a-zA-Z0-9 _\-.]{1,100}$")
 
# Explicit XSS patterns (defense-in-depth)

BLOCKLIST_PATTERNS = [

    r"<.*?>",              # HTML tags

    r"javascript:",        # JS protocol

    r"on\w+\s*=",          # event handlers

]
 
def validate_folder_name(name: str) -> str:

    if not name:

        raise HTTPException(status_code=400, detail="Folder name cannot be empty")
 
    name = name.strip()
 
    if len(name) > 100:

        raise HTTPException(status_code=400, detail="Folder name too long")
 
    # Block obvious XSS attempts

    for pattern in BLOCKLIST_PATTERNS:

        if re.search(pattern, name, re.IGNORECASE):

            raise HTTPException(status_code=400, detail="Invalid folder name")
 
    # Allow only safe characters

    if not FOLDER_NAME_REGEX.match(name):

        raise HTTPException(status_code=400, detail="Invalid characters in folder name")
 
    return name
 