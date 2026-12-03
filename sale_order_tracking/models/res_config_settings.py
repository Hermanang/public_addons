from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    tracking_public_url = fields.Char(related='company_id.tracking_public_url', readonly=False)
    tracking_search_title = fields.Char(related='company_id.tracking_search_title', readonly=False)
    tracking_search_text = fields.Char(related='company_id.tracking_search_text', readonly=False)
    tracking_logo = fields.Image(related='company_id.tracking_logo', readonly=False)
    tracking_sms_enabled = fields.Boolean(related='company_id.tracking_sms_enabled', readonly=False)
    tracking_mail_enabled = fields.Boolean(related='company_id.tracking_mail_enabled', readonly=False)
    tracking_notify_delay = fields.Integer(related='company_id.tracking_notify_delay', readonly=False)
    tracking_search_max_attempts = fields.Integer(
        related='company_id.tracking_search_max_attempts', readonly=False)
    tracking_search_window = fields.Integer(related='company_id.tracking_search_window', readonly=False)
    tracking_public_days = fields.Integer(related='company_id.tracking_public_days', readonly=False)
    tracking_inactive_days = fields.Integer(related='company_id.tracking_inactive_days', readonly=False)
