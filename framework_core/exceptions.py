class BusinessRuleException(Exception):
    """
    Business rule exception: the item becomes FAILED, with no retry and no application restart.

    Any other exception is treated as a System Exception (with retry and restart),
    as in the ReFramework. That's why there is no SystemException class.
    """
    pass


def describe_error(error: BaseException) -> str:
    """
    Text recorded in the queue's ErrorMessage and in the run summary.
    Business exceptions: their message, written for people. Other errors: the type is
    included, so 'TimeoutError()' or 'KeyError('phone')' never end up as an empty or
    cryptic message (e.g. "KeyError: 'phone'").
    """
    text = str(error).strip()
    if isinstance(error, BusinessRuleException):
        return text or type(error).__name__
    return f"{type(error).__name__}: {text}" if text else type(error).__name__
