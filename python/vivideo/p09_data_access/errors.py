"""公共领域异常与统一 HTTP 状态码映射。"""


class StateError(Exception):
    """表示业务状态、输入校验或资源归属错误。"""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


class ServiceError(Exception):
    """表示外部依赖或上游服务故障。"""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status
