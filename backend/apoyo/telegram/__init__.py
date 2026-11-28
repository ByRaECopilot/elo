"""Bot de Telegram (api-contract §5, functional §8). No alcanza `executor`, `belo`, `pipeline`, `guardian`,
`planner`, `policy` ni `verification`: recibe lo que necesita como puertos."""

from .bot import TelegramBot
from .invites import BotIdentity, TelegramInviteIssuer
from .notifier import TelegramNotifier
from .outbox import Outbox
from .runtime import TelegramRuntime
from .transport import BotApi, TelegramApiError, TelegramTransport
from .views import (
    ApprovalNotice,
    CutNotice,
    SpaceViews,
    VerificationOutcome,
    VerificationPrompt,
)

__all__ = [
    "ApprovalNotice", "BotApi", "BotIdentity", "CutNotice", "Outbox", "SpaceViews", "TelegramApiError", "TelegramBot",
    "TelegramInviteIssuer", "TelegramNotifier", "TelegramRuntime", "TelegramTransport", "VerificationOutcome",
    "VerificationPrompt",
]
