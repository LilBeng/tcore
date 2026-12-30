from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BotConfig:
    token: str
    admin_id: int
