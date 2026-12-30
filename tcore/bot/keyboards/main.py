from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def main_menu(is_admin: bool = False) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for text, data in [
        ("💼 Аккаунт", "account"),
        ("📊 Баланс", "balance"),
        ("📈 Позиции", "positions"),
        ("📚 История", "history"),
        ("⚙️ Настройки", "settings"),
        ("▶️ Торговля", "trading")
    ]:
        kb.button(text=text, callback_data=data)
    if is_admin:
        kb.button(text="🛠 Администрирование", callback_data="admin")

    kb.adjust(2, 2, 2, 1)
    return kb.as_markup()


def back_menu(is_admin: bool = False) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ Главное меню", callback_data="home")
    if is_admin:
        kb.button(text="🛠 Администрирование", callback_data="admin")
    kb.adjust(1)
    return kb.as_markup()


def admin_menu(running: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(
        text="⏹ Остановить движок" if running else "▶️ Запустить движок",
        callback_data="engine_stop" if running else "engine_start"
    )
    kb.button(text="🔄 Перезапустить движок", callback_data="engine_restart")
    kb.button(text="⬅️ Главное меню", callback_data="home")
    kb.adjust(1)
    return kb.as_markup()


def confirm(action: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Подтвердить", callback_data=f"confirm:{action}")
    kb.button(text="❌ Отмена", callback_data="home")
    kb.adjust(2)
    return kb.as_markup()
