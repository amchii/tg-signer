"""自动化引擎和处理器。"""

__all__ = ["UserAutomation"]


def __getattr__(name: str):
    if name == "UserAutomation":
        from .engine import UserAutomation

        return UserAutomation
    raise AttributeError(name)
