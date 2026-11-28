from common.logger import logger
 
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
MIN_PAGE_SIZE = 1
MIN_PAGE = 1
 
def sanitize_pagination(page: int, page_size: int):
    if page < MIN_PAGE:
        logger.warning(f"Invalid page {page}, resetting to {MIN_PAGE}")
        page = MIN_PAGE
 
    if page_size < MIN_PAGE_SIZE:
        page_size = MIN_PAGE_SIZE

    elif page_size > MAX_PAGE_SIZE:
        page_size = MAX_PAGE_SIZE
 
    return page, page_size
 