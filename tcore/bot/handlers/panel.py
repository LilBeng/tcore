import logging
from html import escape

from aiogram import F, Router
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from tcore.bot.keyboards.main import admin_menu, back_menu, confirm, main_menu
from tcore.bot.services.controller import BotController
from tcore.models.account import TradeAccount
from tcore.models.enums import TradingMode

logger = logging.getLogger(__name__)
router = Router(name="control-panel")


class SettingsForm(StatesGroup):
    risk = State()
    max_position = State()
    max_positions = State()
    api_key = State()
    api_secret = State()


SETTING_STATES = {
    "risk": SettingsForm.risk,
    "max_position": SettingsForm.max_position,
    "max_positions": SettingsForm.max_positions,
    "api_key": SettingsForm.api_key,
    "api_secret": SettingsForm.api_secret,
}

SETTING_LABELS = (
    ("Риск %", "risk"),
    ("Макс. позиция %", "max_position"),
    ("Макс. позиций", "max_positions"),
    ("API Key", "api_key"),
    ("API Secret", "api_secret"),
)


def _money(value) -> str:
    return f"{value:,.5f}" if value is not None else "—"


def _pnl(position) -> str:
    value = position.net_pnl
    if value is None:
        value = position.realized_pnl
    return f"{value:.1f} USDT" if value is not None else "—"


def _is_admin(user_id: int, controller: BotController) -> bool:
    return user_id == controller.admin_id


async def _show_page(call: CallbackQuery, text: str, reply_markup=None) -> None:
    await call.message.edit_text(text, reply_markup=reply_markup, parse_mode="HTML")
    await call.answer()


async def _show_error(call: CallbackQuery, message: str) -> None:
    await call.answer(message, show_alert=True)


async def _home(target: Message | CallbackQuery, controller: BotController, user_id: int) -> None:
    account = await controller.account(user_id)

    if account is None:
        text = "Аккаунт не найден. Нажми /start для регистрации."
    else:
        history = await controller.positions(user_id, False)
        total_pnl = sum(
            (
                position.net_pnl
                if position.net_pnl is not None
                else position.realized_pnl or 0
            )
            for position in history
        )

        trading_status = "🟢 включен" if account.is_active else "🔴 выключен"
        engine_status = "🟢 работает" if controller.engine.is_running else "🔴 остановлен"

        text = (
            f"<b>TCore [{controller.engine.config.trading_mode.name}] - панель управления</b>\n"
            f"Статус: {engine_status}\n\n"
            f"Аккаунт: <b>{account.trading_mode.value.upper()}</b>\n"
            f"Статус: {trading_status}\n"
            f"Net PnL: <code>{total_pnl:.1f} USDT</code>"
        )

    markup = main_menu(_is_admin(user_id, controller))

    if isinstance(target, CallbackQuery):
        await target.message.edit_text(text, reply_markup=markup, parse_mode="HTML")
        await target.answer()
    else:
        await target.answer(text, reply_markup=markup, parse_mode="HTML")


def _positions_keyboard() -> InlineKeyboardMarkup:
    keyboard = InlineKeyboardBuilder()
    keyboard.button(text="🛑 Закрыть все позиции", callback_data="ask_close_all")
    keyboard.button(text="⬅️ Назад", callback_data="home")
    keyboard.adjust(1)
    return keyboard.as_markup()


def _settings_keyboard(account: TradeAccount) -> InlineKeyboardMarkup:
    keyboard = InlineKeyboardBuilder()

    for mode in TradingMode:
        if account.trading_mode != mode:
            keyboard.button(
                text=f"Режим: {mode.upper()}",
                callback_data=f"mode:{mode}",
            )

    for label, field in SETTING_LABELS:
        keyboard.button(text=label, callback_data=f"edit:{field}")

    keyboard.button(text="⬅️ Назад", callback_data="home")
    keyboard.adjust(1)
    return keyboard.as_markup()


@router.message(CommandStart())
async def start(message: Message, controller: BotController) -> None:
    user_id = message.from_user.id
    account = await controller.account(user_id)

    if account is None:
        await controller.register(user_id)
        await message.answer("Аккаунт создан. Добавь API-ключи Bybit в настройках.")

    await _home(message, controller, user_id)


@router.callback_query(F.data == "home")
async def home(call: CallbackQuery, controller: BotController, state: FSMContext) -> None:
    await state.clear()
    await _home(call, controller, call.from_user.id)


@router.callback_query(F.data == "account")
async def account_page(call: CallbackQuery, controller: BotController) -> None:
    account = await controller.account(call.from_user.id)

    if account is None:
        await _show_error(call, "Аккаунт не найден")
        return None

    trading_status = "Включен" if account.is_active else "Выключен"

    if account.api_key and account.api_secret:
        api_status = "Все ключи"
    elif account.api_key:
        api_status = "Только Public"
    elif account.api_secret:
        api_status = "Только Secret"
    else:
        api_status = "Ключи не найдены"

    text = (
        f"<b>Аккаунт {account.id}</b>\n"
        f"Режим: {account.trading_mode.value.upper()}\n"
        f"Статус: {trading_status}\n"
        f"API: {api_status}\n\n"
        f"Риск на сделку: {account.risk_percent}%\n"
        f"Макс. размер позиции: {account.max_position_percent}%\n"
        f"Макс. позиций: {account.max_open_positions}"
    )

    await _show_page(
        call,
        text,
        reply_markup=back_menu(_is_admin(call.from_user.id, controller)),
    )


@router.callback_query(F.data == "balance")
async def balance_page(call: CallbackQuery, controller: BotController) -> None:
    try:
        balance = await controller.balance(call.from_user.id)
        if balance:
            text = (
                "<b>Баланс Bybit (USDT)</b>\n"
                f"Equity: <code>{_money(balance.total_equity)}</code>\n"
                f"Wallet: <code>{_money(balance.wallet_balance)}</code>\n"
                f"Доступно: <code>{_money(balance.available_balance)}</code>"
            )
        else:
            text = "Не удалось получить баланс. Проверьте настройки аккаунта."
    except Exception: # noqa
        logger.exception("Balance request failed")
        text = "Не удалось получить баланс. Подробности записаны в журнал."

    await _show_page(call, text, reply_markup=back_menu())


@router.callback_query(F.data == "positions")
async def positions_page(call: CallbackQuery, controller: BotController) -> None:
    positions = await controller.positions(call.from_user.id, True, 20)

    if not positions:
        text = "<b>Активных позиций нет.</b>"
        keyboard = back_menu()
    else:
        rows = ["<b>Активные позиции</b>"]

        for position in positions:
            rows.append(
                f"\n<b>{escape(position.symbol)}</b> [{escape(position.side.value)}]\n"
                f"Объём: {position.qty}\n"
                f"Вход: {_money(position.entry_price)}\n"
                f"SL: {_money(position.stop_loss)}\n"
                f"TP: {_money(position.take_profit)}\n"
                f"Статус: {position.status.name}"
            )

        text = "\n".join(rows)
        keyboard = _positions_keyboard()

    await _show_page(call, text, reply_markup=keyboard)


@router.callback_query(F.data == "ask_close_all")
async def ask_close(call: CallbackQuery) -> None:
    text = (
        "<b>Закрыть все активные позиции?</b>\n"
        "Это отправит рыночные заявки на Bybit."
    )
    await _show_page(call, text, reply_markup=confirm("close_all"))


@router.callback_query(F.data == "history")
async def history_page(call: CallbackQuery, controller: BotController) -> None:
    try:
        records = await controller.positions(call.from_user.id, False, 10)
        rows = ["<b>Последние закрытия Bybit</b>"]

        for position in records:
            closed_at = position.closed_at or position.updated_at
            date_text = closed_at.strftime("%d.%m.%y") if closed_at else "—"
            rows.append(
                f"\n{date_text} -> {escape(position.symbol)} <code>{_pnl(position)}</code>"
            )

        text = "\n".join(rows) if len(rows) > 1 else "История закрытых сделок пуста."
    except Exception: # noqa
        logger.exception("History request failed")
        text = "История недоступна. Подробности записаны в журнал."

    await _show_page(call, text, reply_markup=back_menu())


@router.callback_query(F.data == "settings")
async def settings_page(call: CallbackQuery, controller: BotController) -> None:
    account = await controller.account(call.from_user.id)

    if account is None:
        await _show_error(call, "Аккаунт не найден")
        return None

    if account.api_key and account.api_secret:
        api_status = "Все ключи"
    elif account.api_key:
        api_status = "Только Public"
    elif account.api_secret:
        api_status = "Только Secret"
    else:
        api_status = "Ключи не найдены"

    text = (
        "<b>Настройки</b>\n"
        f"Режим: {account.trading_mode.value.upper()}\n"
        f"Риск на сделку: {account.risk_percent}%\n"
        f"Макс. размер позиции: {account.max_position_percent}%\n"
        f"Макс. позиций: {account.max_open_positions}\n"
        f"API: {api_status}"
    )

    await _show_page(call, text, reply_markup=_settings_keyboard(account))


@router.callback_query(F.data.startswith("mode:"))
async def set_mode(call: CallbackQuery, controller: BotController) -> None:
    account = await controller.account(call.from_user.id)

    if account is None:
        await _show_error(call, "Аккаунт не найден")
        return None

    mode_value = call.data.split(":", maxsplit=1)[1]
    value = mode_value.split(".", maxsplit=1)[1]

    try:
        account.trading_mode = TradingMode(value.lower())
    except ValueError:
        await _show_error(call, "Неизвестный режим торговли")
        return None

    if not await controller.update_account(account):
        await _show_error(
            call,
            "Отключи торговлю и закрой позиции перед изменением режима",
        )
        return None

    await settings_page(call, controller)


@router.callback_query(F.data.startswith("edit:"))
async def edit_setting(call: CallbackQuery, state: FSMContext) -> None:
    field = call.data.split(":", maxsplit=1)[1]
    target_state = SETTING_STATES.get(field)

    if target_state is None:
        await _show_error(call, "Неизвестная настройка")
        return None

    await state.set_state(target_state)
    await state.update_data(field=field)

    hint = " Для API Secret сообщение будет удалено после обработки."
    await _show_page(
        call,
        f"Отправь новое значение.{hint if field == 'api_secret' else ''}",
        reply_markup=back_menu(),
    )


@router.message(
    StateFilter(
        SettingsForm.risk,
        SettingsForm.max_position,
        SettingsForm.max_positions,
        SettingsForm.api_key,
        SettingsForm.api_secret,
    )
)
async def save_setting(
    message: Message,
    state: FSMContext,
    controller: BotController,
) -> None:
    data = await state.get_data()
    field = data.get("field")
    value = (message.text or "").strip()
    account = await controller.account(message.from_user.id)

    try:
        if account is None:
            raise ValueError("Аккаунт не найден")
        if not value:
            raise ValueError("Значение не должно быть пустым")

        if field in {"risk", "max_position"}:
            number = float(value)
            if not 0 < number <= 100:
                raise ValueError("Значение должно быть больше 0 и не больше 100")

            attribute = "risk_percent" if field == "risk" else "max_position_percent"
            setattr(account, attribute, number)

        elif field == "max_positions":
            number = int(value)
            if not 1 <= number <= 100:
                raise ValueError("Допустимый диапазон: 1–100")
            account.max_open_positions = number

        elif field == "api_key":
            account.api_key = value

        elif field == "api_secret":
            account.api_secret = value

        else:
            raise ValueError("Неизвестная настройка")

        if not await controller.update_account(account):
            raise ValueError("Изменение запрещено: проверь состояние торговли и активные позиции")

    except (ValueError, TypeError) as exc:
        await message.answer(f"Ошибка: {escape(str(exc))}. Попробуй ещё раз.")
        return None

    finally:
        # Секрет не должен оставаться в истории переписки.
        if field == "api_secret":
            try:
                await message.delete()
            except Exception: # noqa
                logger.warning("Could not delete API Secret message", exc_info=True)

    await state.clear()
    await message.answer(
        "Настройка сохранена.",
        reply_markup=main_menu(_is_admin(message.from_user.id, controller)),
    )


@router.callback_query(F.data == "trading")
async def trading_page(call: CallbackQuery, controller: BotController) -> None:
    account = await controller.account(call.from_user.id)

    if account is None:
        await _show_error(call, "Аккаунт не найден")
        return None

    if not (account.api_key and account.api_secret):
        await _show_error(call, "Сначала добавь API Key и Secret")
        return None

    success = await controller.set_trading(account.id, not account.is_active)
    if not success:
        await _show_error(call, "Не удалось изменить состояние торговли")
        return None

    await _home(call, controller, call.from_user.id)


@router.callback_query(F.data == "admin")
async def admin_page(call: CallbackQuery, controller: BotController) -> None:
    if not _is_admin(call.from_user.id, controller):
        await _show_error(call, "Нет доступа")
        return None

    engine_status = "работает" if controller.engine.is_running else "остановлен"
    text = f"<b>Администрирование</b>\nДвижок: {engine_status}"

    await _show_page(
        call,
        text,
        reply_markup=admin_menu(controller.engine.is_running),
    )


@router.callback_query(F.data.in_({"engine_start", "engine_stop", "engine_restart"}))
async def ask_engine_action(call: CallbackQuery, controller: BotController) -> None:
    if not _is_admin(call.from_user.id, controller):
        await _show_error(call, "Нет доступа")
        return None

    action = call.data.removeprefix("engine_")
    await _show_page(
        call,
        f"Подтвердить действие: <b>{escape(action)}</b>?",
        reply_markup=confirm(call.data),
    )


@router.callback_query(F.data.startswith("confirm:"))
async def confirm_action(call: CallbackQuery, controller: BotController) -> None:
    action = call.data.split(":", maxsplit=1)[1]
    is_admin = _is_admin(call.from_user.id, controller)

    if action == "close_all":
        success = await controller.close_positions(call.from_user.id)
        text = (
            "Заявки на закрытие отправлены."
            if success
            else "Не все позиции удалось закрыть. Проверь статусы в панели."
        )

        await _show_page(call, text, reply_markup=back_menu(is_admin))

    elif action in {"engine_start", "engine_stop", "engine_restart"}:
        if not is_admin:
            await _show_error(call, "Недостаточно прав")
            return None

        await _show_page(call, "Команда движку выполнена.", reply_markup=back_menu(is_admin))

        await controller.engine_action(action.removeprefix("engine_"))

    else:
        await _show_error(call, "Неизвестное действие")
        return None

