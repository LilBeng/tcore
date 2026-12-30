from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from tcore.bot.config import BotConfig
from tcore.bot.handlers.panel import router
from tcore.bot.services.controller import BotController
from tcore.service.engine import TradingEngine


async def run_bot(engine: TradingEngine, trading_database_url: str, config: BotConfig) -> None:
    controller = BotController(engine, trading_database_url, config.admin_id)
    bot = Bot(config.token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher["controller"] = controller
    dispatcher.include_router(router)

    await controller.start()
    try:
        await dispatcher.start_polling(bot, allowed_updates=dispatcher.resolve_used_update_types())
    finally:
        await bot.session.close()
        await controller.close()
