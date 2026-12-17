"""Safe errors at the HTTP and child-process boundaries."""
class APIError(ValueError):
    def __init__(self, message, status=422, code="invalid_request"):
        super().__init__(message)
        self.status, self.code = status, code

class SubtitleError(ValueError):
    def __init__(self,message,status=422,code='invalid_subtitle'):
        super().__init__(message);self.status,self.code=status,code
