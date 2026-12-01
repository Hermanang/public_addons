from . import controllers
from . import models


def _post_init_tracking_backfill(env):
    """Rattrapage silencieux de l'historique à l'installation (aucune notification)."""
    env['sale.order']._tracking_backfill(reset=True)
