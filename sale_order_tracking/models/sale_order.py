import logging
import re
import secrets
from datetime import timedelta

from odoo import api, fields, models, tools
from odoo.exceptions import UserError
from odoo.modules import module as odoo_module
from odoo.tools import email_normalize, email_normalize_all, split_every

_logger = logging.getLogger(__name__)

# Alphabet sans caractères ambigus (0/O, 1/I/L) : 31 symboles, 31^8 ≈ 8,5·10^11 codes.
TRACKING_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
TRACKING_CODE_LENGTH = 8


def _tracking_stage_key(stage):
    """Clé d'ordre d'une étape. Ne jamais comparer des recordsets avec ``<`` / ``max()`` :
    Odoo les définit comme des inclusions d'ensembles."""
    return (stage.sequence, stage.id) if stage else (-1, 0)


def _tracking_max_stage(a, b):
    return a if _tracking_stage_key(a) >= _tracking_stage_key(b) else b


# Anneau d'avancement de la page publique : cercle de rayon 52 (viewBox 120×120).
TRACKING_RING_CIRCUMFERENCE = 326.73


def _tracking_ring(position, total, icon, done=False):
    """Valeurs simples de l'anneau : arc rempli, libellé et icône centrale."""
    ratio = 1.0 if done or not total else min(max(position / total, 0.0), 1.0)
    return {
        'icon': icon,
        'done': done,
        'label': "TERMINÉ" if done else "ÉTAPE %s/%s" % (position, total),
        'dasharray': '%.2f' % TRACKING_RING_CIRCUMFERENCE,
        'dashoffset': '%.2f' % (TRACKING_RING_CIRCUMFERENCE * (1 - ratio)),
    }


def _commit_if_not_test(cr):
    if not odoo_module.current_test:
        cr.commit()


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    tracking_code = fields.Char("Code de suivi", copy=False, readonly=True)  # indexé par la contrainte unique
    tracking_code_display = fields.Char("Code de suivi (affiché)", compute='_compute_tracking_code_display')
    tracking_stage_id = fields.Many2one(
        'sale.order.tracking.stage', "Étape de suivi", readonly=True, copy=False, index=True,
        ondelete='restrict')
    tracking_stage_date = fields.Datetime("Étape atteinte le", readonly=True, copy=False)
    tracking_notified_stage_id = fields.Many2one(
        'sale.order.tracking.stage', "Dernière étape notifiée", readonly=True, copy=False,
        ondelete='restrict')
    tracking_alerted_stage_id = fields.Many2one(
        'sale.order.tracking.stage', "Dernière étape alertée", readonly=True, copy=False,
        ondelete='restrict')
    tracking_late = fields.Boolean("Suivi en retard", readonly=True, copy=False)
    tracking_late_activity_id = fields.Many2one(
        'mail.activity', "Activité de retard", readonly=True, copy=False, ondelete='set null')
    tracking_line_ids = fields.One2many(
        'sale.order.tracking.line', 'order_id', "Historique de suivi", readonly=True, copy=False)
    tracking_base_url = fields.Char("Adresse de la page de suivi", compute='_compute_tracking_url')
    tracking_url = fields.Char("Lien de suivi", compute='_compute_tracking_url')
    tracking_pickup_shop = fields.Char("Boutique de retrait", compute='_compute_tracking_pickup')
    tracking_manual_available = fields.Boolean(compute='_compute_tracking_manual_available')
    tracking_pickup_name = fields.Char("Informations de retrait", compute='_compute_tracking_pickup')

    _sql_constraints = [
        ('tracking_code_uniq', 'unique(tracking_code)', "Le code de suivi doit être unique."),
    ]

    # ------------------------------------------------------------------
    # Champs calculés
    # ------------------------------------------------------------------

    @api.depends('tracking_code')
    def _compute_tracking_code_display(self):
        for order in self:
            code = order.tracking_code
            order.tracking_code_display = f"{code[:4]}-{code[4:]}" if code else False

    @api.depends('tracking_code', 'company_id.tracking_public_url')
    def _compute_tracking_url(self):
        """Adresse dédiée au suivi (sous-domaine public) si elle est réglée, sinon celle de l'ERP.
        Seuls les liens de suivi en dépendent : les autres liens (portail, documents) restent
        sur l'adresse de l'ERP."""
        for order in self:
            public_url = (order.company_id.tracking_public_url or '').strip().rstrip('/')
            base_url = public_url or order.get_base_url()
            order.tracking_base_url = base_url
            order.tracking_url = f"{base_url}/track/{order.tracking_code}" if order.tracking_code else False

    @api.depends('state', 'tracking_stage_id')
    def _compute_tracking_manual_available(self):
        for order in self:
            order.tracking_manual_available = bool(order.state == 'sale' and order._tracking_next_manual_stage())

    def _tracking_next_manual_stage(self):
        """Prochaine étape manuelle à valider (bouton masqué s'il n'y en a pas)."""
        self.ensure_one()
        order = self.sudo()
        stages = self.env['sale.order.tracking.stage']._get_tracking_stages(order.company_id)
        current_key = _tracking_stage_key(order.tracking_stage_id)
        return stages.filtered(
            lambda s: s.trigger_type == 'manual'
            and _tracking_stage_key(s) > current_key
            and not order._tracking_trigger_reached(s)
        )[:1]

    @api.depends('warehouse_id', 'picking_ids.state')
    def _compute_tracking_pickup(self):
        for order in self:
            location = order._tracking_get_pickup_location()
            shop = location.warehouse_id.name or False
            order.tracking_pickup_shop = shop
            # Jamais l'adresse du partenaire de l'entrepôt (TD15).
            order.tracking_pickup_name = location.customer_pickup_info or shop

    # ------------------------------------------------------------------
    # Code de suivi
    # ------------------------------------------------------------------

    @api.model
    def _tracking_generate_code(self):
        while True:
            code = ''.join(secrets.choice(TRACKING_ALPHABET) for _i in range(TRACKING_CODE_LENGTH))
            if not self.sudo().with_context(active_test=False).search_count([('tracking_code', '=', code)]):
                return code

    @api.model
    def _tracking_normalize_code(self, raw):
        return re.sub(r'[^A-Za-z0-9]', '', raw or '').upper()

    # ------------------------------------------------------------------
    # Recherche publique (TD11)
    # ------------------------------------------------------------------

    @api.model
    def _tracking_find_by_code(self, raw_code):
        Order = self.sudo()
        code = self._tracking_normalize_code(raw_code)
        if len(code) != TRACKING_CODE_LENGTH:
            return Order.browse()
        order = Order.search([('tracking_code', '=', code), ('state', '=', 'sale')], limit=1)
        return order._tracking_filter_public()

    @api.model
    def _tracking_find_by_name_contact(self, raw_name, raw_contact):
        """N° de commande + téléphone ou email. Le n° seul est refusé (séquentiel → énumérable)."""
        Order = self.sudo()
        name = (raw_name or '').strip().upper()
        contact = (raw_contact or '').strip()
        if not name or not contact:
            return Order.browse()
        order = Order.search([('name', '=', name), ('state', '=', 'sale')], limit=1)
        if not order:
            return order
        # Client, adresse de facturation et de livraison de la commande.
        partners = order.partner_id | order.partner_invoice_id | order.partner_shipping_id
        if '@' in contact:
            wanted = email_normalize(contact)
            matched = bool(wanted) and any(
                wanted in email_normalize_all(partner.email or '') for partner in partners)
        else:
            matched = any(self._tracking_phone_match(partner, contact, order.company_id) for partner in partners)
        return order._tracking_filter_public() if matched else Order.browse()

    def _tracking_filter_public(self):
        """Commandes encore consultables publiquement.

        Une commande n'est plus accessible par code ou lien :
        - remise au client (étape « remise ») depuis plus de ``tracking_public_days`` jours ;
        - ou sans changement d'étape depuis plus de ``tracking_inactive_days`` jours, quelle
          que soit l'étape (opérations jamais validées).
        Le nombre de codes valides reste borné aux commandes en cours, ce qui limite l'intérêt
        d'un essai de codes au hasard.
        """
        now = fields.Datetime.now()

        def is_public(order):
            company = order.company_id
            last_change = order.tracking_stage_date or order.date_order
            if last_change and last_change < now - timedelta(days=company.tracking_inactive_days or 90):
                return False
            return not (
                order.tracking_stage_id.trigger_type == 'delivered'
                and order.tracking_stage_date
                and order.tracking_stage_date < now - timedelta(days=company.tracking_public_days or 30)
            )
        return self.filtered(is_public)

    @api.model
    def _tracking_phone_match(self, partner, raw, company):
        country = company.country_id or partner.country_id
        e164 = partner._phone_format(number=raw, country=country, force_format='E164')
        if e164:
            candidates = {partner.phone_sanitized} if partner.phone_sanitized else set()
            for number in (partner.mobile, partner.phone):
                if number:
                    candidates.add(partner._phone_format(
                        number=number, country=partner.country_id or company.country_id, force_format='E164'))
            if e164 in candidates:
                return True
        # Repli : 9 derniers chiffres (numéros saisis sans indicatif).
        digits = re.sub(r'\D', '', raw or '')
        if len(digits) < 9:
            return False
        for number in (partner.phone, partner.mobile):
            number_digits = re.sub(r'\D', '', number or '')
            if len(number_digits) >= 9 and number_digits[-9:] == digits[-9:]:
                return True
        return False

    # ------------------------------------------------------------------
    # Évaluation des déclencheurs (TD13) et applicabilité (TD14)
    # ------------------------------------------------------------------

    def _tracking_pickings(self):
        self.ensure_one()
        return self.sudo().picking_ids.filtered(lambda p: p.state != 'cancel')

    def _tracking_trigger_pickings(self, stage):
        """Pickings qui satisfont (ou portent) le déclencheur d'une étape d'opérations."""
        self.ensure_one()
        pickings = self._tracking_pickings()
        trigger = stage.trigger_type
        if trigger == 'picking_type':
            return pickings.filtered(lambda p: p.picking_type_id in stage.picking_type_ids)
        if trigger == 'pickup_location':
            return pickings.filtered(lambda p: p.state == 'done' and p.location_dest_id.is_customer_pickup)
        if trigger == 'delivered':
            return pickings.filtered(lambda p: p.state == 'done' and p.location_dest_id.usage == 'customer')
        return pickings.browse()

    def _tracking_trigger_reached(self, stage):
        self.ensure_one()
        order = self.sudo()
        trigger = stage.trigger_type
        pickings = order._tracking_pickings()
        if trigger == 'confirm':
            return order.state == 'sale'
        if trigger == 'picking_type':
            typed = order._tracking_trigger_pickings(stage)
            return bool(typed) and all(p.state == 'done' for p in typed)
        if trigger == 'pickup_location':
            return (
                any(p.state == 'done' and p.location_dest_id.is_customer_pickup for p in pickings)
                and all(p.state == 'done' for p in pickings if p.location_dest_id.usage != 'customer')
            )
        if trigger == 'delivered':
            return (
                any(p.state == 'done' and p.location_dest_id.usage == 'customer' for p in pickings)
                and all(p.state == 'done' for p in pickings)
            )
        if trigger == 'manual':
            return any(line.stage_id == stage and line.date_reached for line in order.tracking_line_ids)
        return order._tracking_trigger_reached_extra(stage)

    def _tracking_trigger_reached_extra(self, stage):
        """Point d'extension pour d'autres déclencheurs (ex. pont achats)."""
        return False

    def _tracking_stage_applicable(self, stage):
        """Une étape d'opérations est « sans objet » (masquée) tant qu'aucune opération
        correspondante n'existe (D5/TD14)."""
        self.ensure_one()
        trigger = stage.trigger_type
        if trigger == 'picking_type':
            return bool(self._tracking_trigger_pickings(stage))
        if trigger == 'pickup_location':
            return bool(self._tracking_pickings()) and bool(self._tracking_get_pickup_location())
        if trigger == 'delivered':
            return bool(self._tracking_pickings())
        if trigger in ('confirm', 'manual'):
            return True
        return self._tracking_stage_applicable_extra(stage)

    def _tracking_stage_applicable_extra(self, stage):
        return True

    def _tracking_get_pickup_location(self):
        """Emplacement de retrait affiché : celui de l'entrepôt de la commande (TD15) ;
        à défaut, destination de retrait du dernier picking validé."""
        Location = self.env['stock.location'].sudo()
        if not self:
            return Location
        self.ensure_one()
        order = self.sudo()
        if order.warehouse_id:
            location_id = Location._tracking_pickup_location_id(order.warehouse_id.id)
            if location_id:
                return Location.browse(location_id)
        done = order.picking_ids.filtered(
            lambda p: p.state == 'done' and p.location_dest_id.is_customer_pickup and p.date_done
        ).sorted('date_done')[-1:]
        return done.location_dest_id

    def _tracking_reached_date(self, stage):
        """Date reconstituée d'atteinte d'une étape (rattrapage uniquement)."""
        self.ensure_one()
        trigger = stage.trigger_type
        if trigger == 'confirm':
            return self.date_order
        if trigger in ('picking_type', 'pickup_location', 'delivered'):
            dates = self._tracking_trigger_pickings(stage).filtered('date_done').mapped('date_done')
            if trigger == 'pickup_location':
                # La marchandise n'est prête qu'à la dernière opération amont validée.
                dates += self._tracking_pickings().filtered(
                    lambda p: p.location_dest_id.usage != 'customer' and p.date_done
                ).mapped('date_done')
            if trigger == 'delivered':
                dates += self._tracking_pickings().filtered('date_done').mapped('date_done')
            return max(dates) if dates else False
        if trigger == 'manual':
            line = self.tracking_line_ids.filtered(lambda l: l.stage_id == stage)
            return line.date_reached or False
        return self._tracking_reached_date_extra(stage)

    def _tracking_reached_date_extra(self, stage):
        return False

    # ------------------------------------------------------------------
    # Rafraîchissement (D6, TD8, TD9)
    # ------------------------------------------------------------------

    def _tracking_refresh(self):
        Stage = self.env['sale.order.tracking.stage']
        Line = self.env['sale.order.tracking.line'].sudo()
        backfill = self.env.context.get('tracking_backfill')
        now = fields.Datetime.now()
        for order in self.sudo():
            if order.state != 'sale':
                continue
            stages = Stage._get_tracking_stages(order.company_id)
            if not stages:
                continue
            current = order.tracking_stage_id
            reset = bool(current) and current not in stages
            if reset:
                # Étape archivée ou d'une autre société : on repart des étapes actives (F1).
                # Changement de configuration = silencieux : pas de nouvelle notification (#6).
                order._tracking_close_late_activity(
                    feedback=self.env._("Configuration des étapes de suivi modifiée."))
                order.tracking_line_ids.filtered(lambda l: l.stage_id not in stages).unlink()
                order.write({'tracking_stage_id': False, 'tracking_stage_date': False, 'tracking_late': False})
                current = Stage.browse()

            reached = stages.filtered(order._tracking_trigger_reached)
            computed = reached[-1:]
            new = _tracking_max_stage(current, computed)  # monotonie : on ne recule jamais

            lines = {line.stage_id.id: line for line in order.tracking_line_ids}
            to_create = []
            for stage in reached:
                if stage.id not in lines:
                    date = order._tracking_reached_date(stage) if backfill else now
                    to_create.append({'order_id': order.id, 'stage_id': stage.id, 'date_reached': date})
            new_key = _tracking_stage_key(new)
            for stage in stages:
                if (
                    _tracking_stage_key(stage) < new_key
                    and stage not in reached
                    and stage.id not in lines
                    and order._tracking_stage_applicable(stage)
                ):
                    # Étape sautée : passée sans date (D6).
                    to_create.append({'order_id': order.id, 'stage_id': stage.id, 'date_reached': False})
            if to_create:
                Line.create(to_create)

            if new != current:
                new_line = order.tracking_line_ids.filtered(lambda l: l.stage_id == new)
                order.write({
                    'tracking_stage_id': new.id,
                    'tracking_stage_date': new_line.date_reached or now,
                    'tracking_late': False,
                })
                order._tracking_close_late_activity()
            if reset:
                order._tracking_silence_markers(stages)

    def _tracking_silence_markers(self, stages, alert=True):
        """Aligne les marqueurs sur l'étape courante sans notifier ni alerter.

        Le marqueur de notification n'est jamais abaissé : un client déjà prévenu d'une
        étape plus avancée ne reçoit pas de doublon quand la commande y revient.
        Le marqueur d'alerte n'est posé que si ``alert`` (sinon une commande réellement
        en retard reste alertable).
        """
        for order in self.sudo():
            stage = order.tracking_stage_id
            notified = order.tracking_notified_stage_id
            if notified not in stages:
                notified = notified.browse()
            vals = {}
            target = _tracking_max_stage(notified, stage)
            if target != order.tracking_notified_stage_id:
                vals['tracking_notified_stage_id'] = target.id
            alerted = order.tracking_alerted_stage_id
            if alerted and alerted not in stages:
                vals['tracking_alerted_stage_id'] = False
                alerted = alerted.browse()
            if alert and alerted != stage:
                vals['tracking_alerted_stage_id'] = stage.id
            if vals:
                order.write(vals)

    def _tracking_refresh_safe(self):
        """Rafraîchissement isolé : une erreur de suivi ne bloque jamais une validation."""
        for order in self:
            try:
                with self.env.cr.savepoint():
                    order._tracking_refresh()
            except Exception:  # noqa: BLE001 — le suivi ne doit jamais casser l'opération métier
                _logger.error("Suivi de commande : erreur de rafraîchissement pour %s",
                              order.name, exc_info=True)

    def _tracking_close_late_activity(self, feedback=None):
        for order in self.sudo():
            activity = order.tracking_late_activity_id
            if not activity:
                continue
            if activity.exists():
                activity.action_feedback(feedback=feedback or self.env._("Étape suivante atteinte."))
            if order.tracking_late_activity_id:
                order.write({'tracking_late_activity_id': False})

    # ------------------------------------------------------------------
    # Hooks
    # ------------------------------------------------------------------

    def _action_confirm(self):
        res = super()._action_confirm()
        for order in self.sudo():
            if not order.tracking_code:
                order.tracking_code = order._tracking_generate_code()
        self._tracking_refresh_safe()
        for order in self.sudo():
            # Reconfirmation après annulation : pas de nouvelle notification de l'étape courante (#6).
            if (order.tracking_notified_stage_id and order.tracking_stage_id
                    and order.tracking_notified_stage_id != order.tracking_stage_id):
                order.tracking_notified_stage_id = order.tracking_stage_id
        return res

    def _action_cancel(self):
        # sale_stock annule les pickings avant le passage à « cancel » : on évite un
        # rafraîchissement inutile pendant ce temps (#16).
        res = super(SaleOrder, self.with_context(tracking_skip_refresh=True))._action_cancel()
        for order in self.sudo():
            try:
                with self.env.cr.savepoint():
                    order._tracking_reset()
            except Exception:  # noqa: BLE001
                _logger.error("Suivi de commande : erreur de remise à zéro pour %s",
                              order.name, exc_info=True)
        return res

    def _tracking_reset(self):
        """Annulation : suivi réinitialisé ; code et dernière étape notifiée conservés."""
        for order in self.sudo():
            order._tracking_close_late_activity()
            order.tracking_line_ids.unlink()
            vals = {
                fname: False
                for fname in ('tracking_stage_id', 'tracking_stage_date', 'tracking_late', 'tracking_alerted_stage_id')
                if order[fname]
            }
            if vals:
                order.write(vals)

    def action_tracking_mark_manual(self):
        self.check_access('write')
        for order in self:
            sudo_order = order.sudo()
            stage = order._tracking_next_manual_stage()
            if not stage or sudo_order.state != 'sale':
                raise UserError(self.env._("Aucune étape manuelle à valider pour la commande %s.", order.name))
            now = fields.Datetime.now()
            line = sudo_order.tracking_line_ids.filtered(lambda l: l.stage_id == stage)
            if line:
                line.date_reached = now
            else:
                self.env['sale.order.tracking.line'].sudo().create({
                    'order_id': order.id, 'stage_id': stage.id, 'date_reached': now,
                })
            sudo_order._tracking_refresh()
        return True

    # ------------------------------------------------------------------
    # Rattrapage silencieux
    # ------------------------------------------------------------------

    @api.model
    def _tracking_backfill(self, reset=True):
        """Calcule le suivi des commandes confirmées sans notifier (historique).

        Appelé à l'installation, par le script de paramétrage, après un changement
        d'ordre des étapes et par l'action « Recalculer le suivi (sans notifier) ».

        ``reset`` recalcule l'historique (dates reconstituées) sans rien perdre :
        l'étape courante est conservée tant qu'elle est active (on ne recule jamais),
        les étapes manuelles validées sont gardées, les activités de retard ouvertes
        restent ouvertes et le marqueur de notification n'est jamais abaissé.
        Le marqueur d'alerte n'est posé que pour une commande qui change d'étape ou n'en
        avait pas : l'historique n'est pas alerté, un retard réel reste alertable.
        """
        Stage = self.env['sale.order.tracking.stage']
        orders = self.sudo() or self.sudo().search([('state', '=', 'sale')])
        orders = orders.filtered(lambda o: o.state == 'sale')
        stages_by_company = {}
        for batch_ids in split_every(200, orders.ids):
            batch = self.sudo().browse(batch_ids)
            for order in batch.filtered(lambda o: not o.tracking_code):
                order.tracking_code = order._tracking_generate_code()
            before = {order.id: order.tracking_stage_id for order in batch}
            if reset:
                # Suppression groupée (un unlink vide tout le cache ORM).
                batch.tracking_line_ids.filtered(
                    lambda l: not (l.stage_id.trigger_type == 'manual' and l.date_reached)
                    and l.stage_id != l.order_id.tracking_stage_id
                ).unlink()
            batch.with_context(tracking_backfill=True)._tracking_refresh_safe()
            for order in batch:
                company = order.company_id
                if company not in stages_by_company:
                    stages_by_company[company] = Stage._get_tracking_stages(company)
                changed = order.tracking_stage_id != before[order.id] or not order.tracking_alerted_stage_id
                order._tracking_silence_markers(stages_by_company[company], alert=changed)
            self.env.flush_all()
        return True

    # ------------------------------------------------------------------
    # Frise
    # ------------------------------------------------------------------

    def _tracking_get_timeline(self):
        self.ensure_one()
        order = self.sudo()
        stages = self.env['sale.order.tracking.stage']._get_tracking_stages(order.company_id)
        lines = {line.stage_id.id: line for line in order.tracking_line_ids}
        current = order.tracking_stage_id
        current_key = _tracking_stage_key(current)
        timeline = []
        for stage in stages:
            line = lines.get(stage.id)
            if not line and not order._tracking_stage_applicable(stage):
                continue
            key = _tracking_stage_key(stage)
            if stage == current:
                state = 'current'
            elif key < current_key:
                state = 'done'
            else:
                state = 'todo'
            timeline.append({
                'stage': stage,
                'name': stage.name,
                'description': stage.description,
                'trigger_type': stage.trigger_type,
                'state': state,
                'date': line.date_reached if line else False,
            })
        return timeline

    def _tracking_get_public_values(self):
        """Seules données transmises à la page publique de suivi.

        Valeurs simples (jamais d'enregistrement) : le gabarit ne peut rien afficher
        d'autre — ni prix, ni produits, ni adresse ou nom du client, ni document.
        """
        self.ensure_one()
        order = self.sudo()
        company = order.company_id
        lang = order.partner_id.lang or company.partner_id.lang or 'fr_FR'
        order = order.with_context(lang=lang)
        tz = company.partner_id.tz or order.user_id.tz or 'UTC'
        env = order.env

        def fmt_day(dt):
            if not dt:
                return False
            local = fields.Datetime.context_timestamp(order.with_context(tz=tz), dt)
            return tools.format_date(env, local.date(), lang_code=lang, date_format='d MMM')

        stage = order.tracking_stage_id
        current = {
            'name': stage.name,
            'description': stage.description or False,
            'kind': {'pickup_location': 'pickup', 'delivered': 'delivered'}.get(stage.trigger_type, 'progress'),
            'date': tools.format_datetime(
                env, order.tracking_stage_date, tz=tz, dt_format="d MMMM 'à' HH'h'mm", lang_code=lang,
            ) if order.tracking_stage_date else False,
        }
        pickup = False
        if current['kind'] == 'pickup':
            location = order._tracking_get_pickup_location()
            pickup = {
                'shop': location.warehouse_id.name or False,
                'info': location.customer_pickup_info or False,
                'phone': location.customer_pickup_phone or company.phone or False,
                # Seul un lien https est rendu (jamais javascript:, data:…).
                'map_url': (location.customer_pickup_map_url or '').strip() or False,
            }
            if pickup['map_url'] and not pickup['map_url'].lower().startswith('https://'):
                pickup['map_url'] = False
            pickup['phone_uri'] = re.sub(r'[^0-9+]', '', pickup['phone'] or '') or False
        timeline = order._tracking_get_timeline()
        delivered = current['kind'] == 'delivered'
        index = next((i for i, step in enumerate(timeline) if step['state'] == 'current'), len(timeline) - 1)
        return {
            'company_name': company.name,
            'company_logo': company._tracking_logo_url(),
            'order_name': order.name,
            'code': order.tracking_code_display,
            'current': current,
            'pickup': pickup,
            'progress': _tracking_ring(index + 1, len(timeline), stage.icon or 'check', delivered),
            'timeline': [{
                'name': step['name'],
                'state': step['state'],
                'date': fmt_day(step['date']),
                # Étapes franchies d'une commande en cours : coche ; sinon l'icône de l'étape.
                'icon': 'check' if step['state'] == 'done' and not delivered else (step['stage'].icon or 'check'),
            } for step in timeline],
        }

    # ------------------------------------------------------------------
    # Notifications (D7, TD3)
    # ------------------------------------------------------------------

    @api.model
    def _cron_tracking_notify(self):
        now = fields.Datetime.now()
        for company in self.env['res.company'].sudo().search([]):
            cutoff = now - timedelta(minutes=company.tracking_notify_delay or 0)
            # Un domaine ne compare pas deux champs (#4) : requête SQL pour ne charger que
            # les commandes dont l'étape diffère de la dernière notifiée (F9).
            self.env.flush_all()
            self.env.cr.execute("""
                SELECT id FROM sale_order
                 WHERE company_id = %s AND state = 'sale'
                   AND tracking_stage_id IS NOT NULL AND tracking_stage_date <= %s
                   AND tracking_stage_id IS DISTINCT FROM tracking_notified_stage_id
            """, (company.id, cutoff))
            orders = self.sudo().browse([row[0] for row in self.env.cr.fetchall()])
            orders = orders.filtered(
                lambda o: _tracking_stage_key(o.tracking_stage_id) > _tracking_stage_key(o.tracking_notified_stage_id)
            )
            for order in orders:
                try:
                    with self.env.cr.savepoint():
                        order._tracking_notify_current_stage()
                except Exception:  # noqa: BLE001
                    _logger.error("Suivi de commande : erreur de notification pour %s",
                                  order.name, exc_info=True)
                # Commit par commande : marqueur et messages en file partent ensemble (#8).
                _commit_if_not_test(self.env.cr)

    def _tracking_notify_current_stage(self):
        self.ensure_one()
        order = self.sudo()
        stage = order.tracking_stage_id
        previous = order.tracking_notified_stage_id
        company = order.company_id
        new = _tracking_max_stage(previous, stage)
        # Marqueur posé avant l'envoi ; SMS et email sont mis en file et ne partent
        # qu'après le commit : une erreur annule tout, rien n'est envoyé deux fois (F1).
        if new != previous:
            order.write({'tracking_notified_stage_id': new.id})
        if (stage.notify
                and _tracking_stage_key(stage) > _tracking_stage_key(previous)
                and (company.tracking_sms_enabled or company.tracking_mail_enabled)):
            order._tracking_send_notification(stage)

    def _tracking_send_notification(self, stage):
        self.ensure_one()
        order = self.sudo()
        company = order.company_id
        partner = order.partner_id
        sent = False
        if company.tracking_sms_enabled and (partner.phone_sanitized or partner.mobile or partner.phone):
            template = stage.sms_template_id or self.env.ref(
                'sale_order_tracking.sms_template_tracking_default', raise_if_not_found=False)
            order._message_sms_with_template(
                template=template, partner_ids=partner.ids, put_in_queue=True)
            sms_cron = self.env.ref('sms.ir_cron_sms_scheduler_action', raise_if_not_found=False)
            if sms_cron:
                sms_cron._trigger()
            sent = True
        if company.tracking_mail_enabled and partner.email:
            template = stage.mail_template_id or self.env.ref(
                'sale_order_tracking.mail_template_tracking_default', raise_if_not_found=False)
            if template:
                template.send_mail(order.id, force_send=False)
                order.message_post(
                    body=self.env._("Email de suivi envoyé : %s", stage.name),
                    message_type='notification', subtype_xmlid='mail.mt_note',
                )
                sent = True
        if not sent:
            order.message_post(
                body=self.env._("Suivi : client non notifié (aucun téléphone ni email)."),
                message_type='notification', subtype_xmlid='mail.mt_note',
            )
        return sent

    # ------------------------------------------------------------------
    # Alertes de retard (D8)
    # ------------------------------------------------------------------

    @api.model
    def _cron_tracking_late(self):
        now = fields.Datetime.now()
        # Activité de retard close ou supprimée à la main : le drapeau suit (F10).
        stale = self.sudo().search([('tracking_late', '=', True), ('tracking_late_activity_id', '=', False)])
        if stale:
            stale.write({'tracking_late': False})
        self.env.flush_all()
        self.env.cr.execute("""
            SELECT so.id FROM sale_order so
              JOIN sale_order_tracking_stage st ON st.id = so.tracking_stage_id
             WHERE so.state = 'sale' AND st.max_days > 0 AND so.tracking_stage_date IS NOT NULL
               AND so.tracking_stage_date + st.max_days * INTERVAL '1 day' < %s
               AND so.tracking_alerted_stage_id IS DISTINCT FROM so.tracking_stage_id
        """, (now,))
        orders = self.sudo().browse([row[0] for row in self.env.cr.fetchall()])
        # Une commande sans aucune opération n'attend rien : pas d'alerte (F11).
        orders = orders.filtered(lambda o: o._tracking_pickings())
        for order in orders:
            try:
                with self.env.cr.savepoint():
                    order._tracking_schedule_late_activity()
            except Exception:  # noqa: BLE001
                _logger.error("Suivi de commande : erreur d'alerte de retard pour %s",
                              order.name, exc_info=True)
            _commit_if_not_test(self.env.cr)

    def _tracking_schedule_late_activity(self):
        self.ensure_one()
        order = self.sudo()
        stage = order.tracking_stage_id
        candidates = [stage.alert_user_id, order.user_id,
                      self.env.ref('base.user_admin', raise_if_not_found=False)]
        user = next((u for u in candidates if u and u.active), self.env['res.users'])
        activity = order.activity_schedule(
            'mail.mail_activity_data_todo',
            date_deadline=fields.Date.context_today(order),
            summary=self.env._("Suivi en retard : %s", stage.name),
            note=self.env._("Commande à l'étape « %(stage)s » depuis plus de %(days)s jours.",
                            stage=stage.name, days=stage.max_days),
            **({'user_id': user.id} if user else {}),
        )
        order.write({
            'tracking_alerted_stage_id': stage.id,
            'tracking_late': True,
            'tracking_late_activity_id': activity.id,
        })
