"""Web 端与桌面端共用的业务服务层。

这里只放与 UI 框架无关的逻辑：参数解析、校验、文件规则、任务提交编排。
所有需要访问外部资源（文件系统、FFmpeg、任务管理器）的函数都显式接收依赖，
便于两个客户端用同一套规则、各自的运行环境调用。
"""


class ServiceError(Exception):
    """服务层错误，status 用于 HTTP 路由映射错误码。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status
