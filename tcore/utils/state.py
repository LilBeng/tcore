from enum import Enum


class StrategyState(int, Enum):
    NEW = 0
    BELOW = 1
    ABOVE = 2
    ARMED = 3
    MISSED = 4
    ENTERED = 5
