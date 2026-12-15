class TelegramAPIError(Exception):
    def __init__(self, message="error"):
        super().__init__(message)
        self.message = message


class TelegramBadRequest(TelegramAPIError):
    pass


class TelegramForbiddenError(TelegramAPIError):
    pass


class TelegramRetryAfter(TelegramAPIError):
    retry_after = 1
