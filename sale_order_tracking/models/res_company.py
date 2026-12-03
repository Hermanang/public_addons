import base64
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.mimetypes import guess_mimetype


class ResCompany(models.Model):
    _inherit = 'res.company'

    tracking_logo = fields.Image(
        "Logo de la page de suivi", max_width=600, max_height=200,
        help="Affiché sur le bandeau de couleur principale (marine) de la page de suivi et des "
             "emails : utiliser une version claire du logo (PNG, JPEG ou WebP). "
             "Sans logo, le nom de la société est affiché.",
    )
    tracking_public_url = fields.Char(
        "Adresse publique du suivi",
        help="Adresse dédiée à la page de suivi, par exemple https://suivi.mondomaine.com, "
             "servie par le reverse proxy. Utilisée dans les SMS, les emails et le bon de "
             "commande. Vide : adresse de l'ERP (web.base.url).",
    )
    tracking_search_title = fields.Char(
        "Accroche de la page de recherche", translate=True, default="Votre commande avance",
        help="Titre du panneau latéral de la page /track (grand écran).",
    )
    tracking_search_text = fields.Char(
        "Texte de la page de recherche", translate=True,
        default="Suivez chaque étape, de la confirmation jusqu'à la remise.",
        help="Texte sous l'accroche du panneau latéral de la page /track (grand écran).",
    )
    tracking_sms_enabled = fields.Boolean(
        "Notifier par SMS", default=False,
        help="Envoie un SMS au client quand sa commande atteint une étape notifiable.",
    )
    tracking_mail_enabled = fields.Boolean(
        "Notifier par email", default=False,
        help="Envoie un email au client quand sa commande atteint une étape notifiable.",
    )
    tracking_notify_delay = fields.Integer(
        "Délai de stabilisation (min)", default=15,
        help="Une notification n'est envoyée que si l'étape n'a pas changé depuis ce délai "
             "(évite plusieurs messages quand plusieurs opérations sont validées à la suite).",
    )
    tracking_search_max_attempts = fields.Integer(
        "Tentatives de recherche max.", default=5,
        help="Nombre d'échecs autorisés par adresse IP sur la page de recherche publique.",
    )
    tracking_search_window = fields.Integer(
        "Fenêtre de limitation (min)", default=15,
        help="Fenêtre glissante de comptage des échecs de recherche (1 à 60 minutes).",
    )

    tracking_public_days = fields.Integer(
        "Accès public après remise (jours)", default=30,
        help="Nombre de jours pendant lesquels une commande remise au client reste consultable "
             "par son code ou son lien de suivi. Passé ce délai, la page répond comme pour un "
             "code inconnu : moins de commandes exposées à un essai de codes au hasard.",
    )

    tracking_inactive_days = fields.Integer(
        "Accès public sans changement d'étape (jours)", default=90,
        help="Une commande dont l'étape n'a pas changé depuis ce nombre de jours n'est plus "
             "consultable publiquement, quelle que soit son étape (commandes dont les "
             "opérations n'ont jamais été validées). Doit dépasser le délai de fabrication "
             "le plus long.",
    )

    _TRACKING_PUBLIC_URL_RE = re.compile(r'^https?://[A-Za-z0-9.-]+(:\d+)?/?$')

    @api.constrains('tracking_public_url')
    def _check_tracking_public_url(self):
        for company in self:
            url = (company.tracking_public_url or '').strip()
            if url and not self._TRACKING_PUBLIC_URL_RE.match(url):
                raise ValidationError(self.env._(
                    "L'adresse publique du suivi doit être de la forme https://suivi.mondomaine.com "
                    "(sans chemin)."))

    @api.constrains('tracking_search_window', 'tracking_search_max_attempts', 'tracking_notify_delay',
                    'tracking_public_days', 'tracking_inactive_days')
    def _check_tracking_settings(self):
        for company in self:
            if not 1 <= company.tracking_search_window <= 60:
                raise ValidationError(self.env._(
                    "La fenêtre de limitation de la recherche doit être comprise entre 1 et 60 minutes."))
            if company.tracking_search_max_attempts < 1:
                raise ValidationError(self.env._(
                    "Le nombre de tentatives de recherche doit être au moins 1."))
            if company.tracking_public_days < 1:
                raise ValidationError(self.env._(
                    "La durée d'accès public après remise doit être d'au moins 1 jour."))
            if company.tracking_inactive_days < company.tracking_public_days:
                raise ValidationError(self.env._(
                    "La durée d'accès sans changement d'étape ne peut pas être inférieure à la "
                    "durée d'accès après remise."))
            if company.tracking_notify_delay < 0:
                raise ValidationError(self.env._(
                    "Le délai de stabilisation ne peut pas être négatif."))

    # Formats raster uniquement : un SVG est un document actif, jamais servi par la page publique.
    _TRACKING_LOGO_MIMETYPES = ('image/png', 'image/jpeg', 'image/webp')

    def _tracking_logo_content(self):
        """(contenu binaire, type MIME) du logo de suivi, ou (False, False)."""
        self.ensure_one()
        logo = self.sudo().tracking_logo
        if not logo:
            return False, False
        content = base64.b64decode(logo)
        mimetype = guess_mimetype(content)
        if mimetype not in self._TRACKING_LOGO_MIMETYPES:
            return False, False
        return content, mimetype

    def _tracking_logo_url(self):
        """URL relative du logo de suivi (servi par /track/logo/<id>), ou False."""
        self.ensure_one()
        content, _mimetype = self._tracking_logo_content()
        return '/track/logo/%s' % self.id if content else False
