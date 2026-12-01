from datetime import timedelta

from odoo import api, fields, models


class SaleOrderTrackingSearchLog(models.TransientModel):
    """Journal des échecs de recherche publique (limitation par IP).

    Modèle transitoire : purgé automatiquement par le cron de nettoyage
    (``transient_age_limit``, 1 h par défaut) — d'où la fenêtre max de 60 min.
    """
    _name = 'sale.order.tracking.search.log'
    _description = "Échec de recherche de suivi de commande"

    ip = fields.Char("Adresse IP", index=True, required=True)

    @api.model
    def _tracking_is_rate_limited(self, ip, company):
        window = company.tracking_search_window or 15
        max_attempts = company.tracking_search_max_attempts or 5
        count = self.sudo().search_count([
            ('ip', '=', ip),
            ('create_date', '>=', fields.Datetime.now() - timedelta(minutes=window)),
        ])
        return count >= max_attempts

    @api.model
    def _tracking_log_failure(self, ip):
        return self.sudo().create({'ip': ip or 'unknown'})
