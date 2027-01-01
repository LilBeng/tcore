
from decimal import Decimal, ROUND_DOWN
from typing import Optional

from tcore.models.account import TradeAccount
from tcore.models.enums import OrderSide
from tcore.models.market import Kline, Instrument
from tcore.models.trading import WalletBalance


def _validate_period(period: int) -> None:
    if period <= 0:
        raise ValueError(f"period must be positive, got {period}")


def calculate_sma(values: list[Decimal], period: int) -> list[Decimal]:
    _validate_period(period)

    result = []
    window_sum = Decimal(0)
    divisor = Decimal(period)

    for i, value in enumerate(values):
        window_sum += value

        if i >= period:
            window_sum -= values[i - period]

        if i >= period - 1:
            result.append(window_sum / divisor)

    return result


def calculate_ema(values: list[Decimal], period: int) -> Optional[Decimal]:
    _validate_period(period)

    if len(values) < period:
        return None

    result = sum(values[:period], Decimal(0)) / period
    multiplier = Decimal(2) / Decimal(period + 1)

    for value in values[period:]:
        result += (value - result) * multiplier

    return result


def calculate_chop(klines: list[Kline], period: int) -> Optional[Decimal]:
    _validate_period(period)

    if len(klines) < period + 1:
        return None

    window = klines[-period:]
    tr_sum = Decimal(0)

    for current, previous in zip(window, klines[-period - 1:-1]):
        tr_sum += max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close)
        )

    highest = max(k.high for k in window)
    lowest = min(k.low for k in window)
    span = highest - lowest

    if span <= 0 or tr_sum <= 0:
        return None

    return Decimal(100) * (tr_sum / span).ln() / Decimal(period).ln()


def calculate_rsi(values: list[Decimal], period: int = 14) -> Optional[Decimal]:
    _validate_period(period)

    if len(values) < period + 1:
        return None

    gains, losses = [], []

    for previous, current in zip(values, values[1:]):
        change = current - previous
        gains.append(max(change, Decimal(0)))
        losses.append(max(-change, Decimal(0)))

    avg_gain = sum(gains[:period], Decimal(0)) / period
    avg_loss = sum(losses[:period], Decimal(0)) / period

    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period

    if avg_gain == 0 and avg_loss == 0:
        return Decimal(50)

    if avg_loss == 0:
        return Decimal(100)

    if avg_gain == 0:
        return Decimal(0)

    rs = avg_gain / avg_loss
    return Decimal(100) - Decimal(100) / (Decimal(1) + rs)


def calculate_macd(
    values: list[Decimal],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9
) -> Optional[tuple[Decimal, Decimal, Decimal]]:
    _validate_period(fast)
    _validate_period(slow)
    _validate_period(signal)

    if fast >= slow:
        raise ValueError("fast must be less than slow")

    if len(values) < slow + signal - 1:
        return None

    fast_ema = []
    slow_ema = []

    fast_value = sum(values[:fast], Decimal(0)) / fast
    slow_value = sum(values[:slow], Decimal(0)) / slow

    fast_mult = Decimal(2) / Decimal(fast + 1)
    slow_mult = Decimal(2) / Decimal(slow + 1)

    for i, close in enumerate(values):
        if i >= fast:
            fast_value += (close - fast_value) * fast_mult

        if i >= fast - 1:
            fast_ema.append(fast_value)

        if i >= slow:
            slow_value += (close - slow_value) * slow_mult

        if i >= slow - 1:
            slow_ema.append(slow_value)

    offset = slow - fast
    macd_values = [f - s for f, s in zip(fast_ema[offset:], slow_ema)]

    macd_value = macd_values[-1]
    signal_value = calculate_ema(macd_values, signal)

    if signal_value is None:
        return None

    return macd_value, signal_value, macd_value - signal_value


def calculate_mfi(klines: list[Kline], period: int = 14) -> Optional[Decimal]:
    _validate_period(period)

    if len(klines) < period + 1:
        return None

    values = [
        ((k.high + k.low + k.close) / Decimal(3), k.volume)
        for k in klines
    ]

    positive = Decimal(0)
    negative = Decimal(0)

    for i in range(len(values) - period, len(values)):
        current_price, volume = values[i]
        previous_price = values[i - 1][0]

        money_flow = current_price * volume

        if current_price > previous_price:
            positive += money_flow
        elif current_price < previous_price:
            negative += money_flow

    if positive == 0 and negative == 0:
        return Decimal(50)

    if negative == 0:
        return Decimal(100)

    if positive == 0:
        return Decimal(0)

    ratio = positive / negative
    return Decimal(100) - Decimal(100) / (Decimal(1) + ratio)


def calculate_cci(klines: list[Kline], period: int = 20) -> Optional[Decimal]:
    _validate_period(period)

    if len(klines) < period:
        return None

    values = [
        (k.high + k.low + k.close) / Decimal(3)
        for k in klines[-period:]
    ]

    mean = sum(values, Decimal(0)) / period
    deviation = sum(
        (abs(value - mean) for value in values),
        Decimal(0)
    ) / period

    if deviation == 0:
        return Decimal(0)

    return (values[-1] - mean) / (Decimal("0.015") * deviation)


def calculate_bollinger_bands(
    values: list[Decimal],
    period: int = 20,
    deviations: Decimal = Decimal(2)
) -> Optional[tuple[Decimal, Decimal, Decimal]]:
    _validate_period(period)

    if deviations < 0:
        raise ValueError("deviations must be non-negative")

    if len(values) < period:
        return None

    window = values[-period:]
    middle = sum(window, Decimal(0)) / period

    variance = sum(
        ((value - middle) ** 2 for value in window),
        Decimal(0)
    ) / period

    std = variance.sqrt()

    return (
        middle + deviations * std,
        middle,
        middle - deviations * std
    )


def calculate_williams_r(
    klines: list[Kline],
    period: int = 14
) -> Optional[Decimal]:
    _validate_period(period)

    if len(klines) < period:
        return None

    values = klines[-period:]
    highest = max(k.high for k in values)
    lowest = min(k.low for k in values)

    if highest == lowest:
        return Decimal(0)

    return Decimal(-100) * (highest - values[-1].close) / (highest - lowest)


def calculate_stoch_rsi(
    values: list[Decimal],
    period: int = 14
) -> Optional[Decimal]:
    _validate_period(period)

    if len(values) < period * 2:
        return None

    gains, losses = [], []

    for previous, current in zip(values, values[1:]):
        change = current - previous
        gains.append(max(change, Decimal(0)))
        losses.append(max(-change, Decimal(0)))

    avg_gain = sum(gains[:period], Decimal(0)) / period
    avg_loss = sum(losses[:period], Decimal(0)) / period

    def calc_rsi(gain: Decimal, loss: Decimal) -> Decimal:
        if gain == 0 and loss == 0:
            return Decimal(50)

        if loss == 0:
            return Decimal(100)

        if gain == 0:
            return Decimal(0)

        rs = gain / loss
        return Decimal(100) - Decimal(100) / (Decimal(1) + rs)

    rsi_values = [calc_rsi(avg_gain, avg_loss)]

    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        rsi_values.append(calc_rsi(avg_gain, avg_loss))

    if len(rsi_values) < period:
        return None

    window = rsi_values[-period:]
    lowest = min(window)
    highest = max(window)

    if highest == lowest:
        return Decimal(0)

    return (window[-1] - lowest) / (highest - lowest)


def calculate_adx_series(klines: list[Kline], period: int) -> list[Decimal]:
    _validate_period(period)

    if len(klines) < period * 2:
        return []

    trs, plus_dms, minus_dms = [], [], []

    for current, previous in zip(klines[1:], klines[:-1]):
        tr = max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close)
        )
        up = current.high - previous.high
        down = previous.low - current.low

        plus_dm = up if up > down and up > 0 else Decimal(0)
        minus_dm = down if down > up and down > 0 else Decimal(0)

        trs.append(tr)
        plus_dms.append(plus_dm)
        minus_dms.append(minus_dm)

    atr = sum(trs[:period], Decimal(0)) / period
    plus_dm = sum(plus_dms[:period], Decimal(0)) / period
    minus_dm = sum(minus_dms[:period], Decimal(0)) / period

    dx_values = []

    def calculate_dx() -> Decimal:
        if atr == 0:
            return Decimal(0)

        plus_di = Decimal(100) * plus_dm / atr
        minus_di = Decimal(100) * minus_dm / atr
        total = plus_di + minus_di

        if total == 0:
            return Decimal(0)

        return Decimal(100) * abs(plus_di - minus_di) / total

    dx_values.append(calculate_dx())

    for i in range(period, len(trs)):
        atr = (atr * (period - 1) + trs[i]) / period
        plus_dm = (plus_dm * (period - 1) + plus_dms[i]) / period
        minus_dm = (minus_dm * (period - 1) + minus_dms[i]) / period

        dx_values.append(calculate_dx())

    if len(dx_values) < period:
        return []

    adx_values = [sum(dx_values[:period], Decimal(0)) / period]

    for value in dx_values[period:]:
        adx_values.append((adx_values[-1] * (period - 1) + value) / period)

    return adx_values


def calculate_adx(klines: list[Kline], period: int) -> Optional[Decimal]:
    values = calculate_adx_series(klines, period)
    return values[-1] if values else None


def calculate_qty(
    account: TradeAccount,
    instrument: Instrument,
    balance: WalletBalance,
    entry_price: Decimal,
    stop_loss: Decimal,
    side: OrderSide
) -> Optional[Decimal]:

    if entry_price <= 0 or stop_loss <= 0:
        return None

    if side == OrderSide.BUY and stop_loss >= entry_price:
        return None

    if side == OrderSide.SELL and stop_loss <= entry_price:
        return None

    if side not in (OrderSide.BUY, OrderSide.SELL):
        return None

    equity = balance.total_equity

    if equity <= 0:
        return None

    risk_percent = Decimal(str(account.risk_percent))
    max_position_percent = Decimal(str(account.max_position_percent))

    if risk_percent <= 0 or max_position_percent <= 0:
        return None

    lot_filter = instrument.lot_size_filter

    min_qty = lot_filter.min_qty
    max_qty = lot_filter.max_qty
    qty_step = lot_filter.qty_step

    if min_qty <= 0 or max_qty <= 0 or qty_step <= 0:
        return None

    risk_amount = equity * risk_percent / Decimal(100)
    price_distance = abs(entry_price - stop_loss)

    qty_by_risk = risk_amount / price_distance

    max_position_value = equity * max_position_percent / Decimal(100)
    qty_by_position = max_position_value / entry_price

    qty = min(qty_by_risk, qty_by_position, max_qty)
    qty = (qty / qty_step).to_integral_value(rounding=ROUND_DOWN) * qty_step

    if qty < min_qty:
        return None

    return qty


def calculate_stop_loss_take_profit(
    side: OrderSide,
    entry_price: Decimal,
    stop_loss: Decimal,
    take_profit: Decimal
) -> Optional[tuple[Decimal, Decimal]]:
    if entry_price <= 0 or stop_loss <= 0 or take_profit <= 0:
        return None

    if side == OrderSide.BUY:
        return entry_price * (1 - stop_loss), entry_price * (1 + take_profit)

    if side == OrderSide.SELL:
        return entry_price * (1 + stop_loss), entry_price * (1 - take_profit)

    return None
