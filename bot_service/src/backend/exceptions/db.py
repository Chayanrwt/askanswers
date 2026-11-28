class DBException(Exception):
    def __init__(self, missing_fields: list):
        super().__init__(missing_fields)


class NotValidThreadError(Exception):
    def __init__(self, message):
        super().__init__(message)


class MessageNotFoundError(Exception):
    def __init__(self, message):
        super().__init__(message)


class PageNumberOutOfRangeError(Exception):
    def __init__(self, message):
        super().__init__(message)


class ThreadNotFoundError(Exception):
    def __init__(self, message):
        super().__init__(message)
