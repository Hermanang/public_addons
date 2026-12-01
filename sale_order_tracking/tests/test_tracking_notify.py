from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.sms.tests.common import SMSCase

from .common import TrackingTopologyMixin, _is_gsm7

# Textes du paramétrage Luxe (source : scripts/luxe/configure_order_tracking.py).
LUXE_SMS_CONFIRMED = (
    "Luxe Optique : votre commande {{ object.name }} est enregistrée. "
    "Suivez-la ici : {{ object.tracking_url }}"
)
LUXE_SMS_READY = (
    "Luxe Optique : vos lunettes vous attendent à la boutique {{ object.tracking_pickup_shop }}. "
    "Détails : {{ object.tracking_url }}"
)
CUSTOMER_NUMBER = '+221771234567'


@tagged('post_install', '-at_install', 'sale_order_tracking')
class TestTrackingNotify(TrackingTopologyMixin, SMSCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_tracking_topology()

    def _cron(self):
        self.env['sale.order']._cron_tracking_notify()
        # SMS mis en file (F1) : envoyés par le cron SMS après commit ; on vide la file ici.
        self.env['sms.sms'].sudo().search([('state', '=', 'outgoing')]).send()

    def _order_mails(self, order):
        return self.env['mail.mail'].sudo().search([('model', '=', 'sale.order'), ('res_id', '=', order.id)])

    # AC 19
    def test_19_deferred_notification(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        with self.mockSMSGateway():
            self._cron()
        self.assertFalse(self._sms, "Étape trop récente : rien ne doit partir")
        self.assertFalse(order.tracking_notified_stage_id)
        self._age_stage(order, minutes=20)
        with self.mockSMSGateway():
            self._cron()
        self.assertSMSIapSent([CUSTOMER_NUMBER], content=order.tracking_url)
        self.assertEqual(len(self._sms), 1)
        self.assertEqual(order.tracking_notified_stage_id, self.s10)
        mails = self._order_mails(order)
        self.assertEqual(len(mails), 1)
        self.assertEqual(mails.recipient_ids, self.customer)
        self.assertNotIn('odoobot', (mails.email_from or '').lower())
        self.assertIn('boutique@example.com', mails.email_from)
        self.assertIn(order.tracking_url, mails.body_html)

    # AC 20
    def test_20_burst_sends_only_last_stage(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        order.tracking_notified_stage_id = self.s10
        self._run_chain_a(order)
        self.assertEqual(order.tracking_stage_id, self.s40)
        self._age_stage(order, minutes=20)
        with self.mockSMSGateway():
            self._cron()
        self.assertFalse(self._sms, "S40 n'est pas notifiable : aucun message")
        self.assertFalse(self._order_mails(order))
        self.assertEqual(order.tracking_notified_stage_id, self.s40)

    def test_20b_burst_stopping_at_ready(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        order.tracking_notified_stage_id = self.s10
        self._run_chain_a(order, until='PACK')
        self.assertEqual(order.tracking_stage_id, self.s30)
        self._age_stage(order, minutes=20)
        with self.mockSMSGateway():
            self._cron()
        self.assertEqual(len(self._sms), 1)
        self.assertEqual(order.tracking_notified_stage_id, self.s30)

    # AC 21
    def test_21_no_duplicate(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._run_chain_a(order, until='PACK')
        self._age_stage(order, minutes=20)
        with self.mockSMSGateway():
            self._cron()
        self.assertEqual(len(self._sms), 1)
        with self.mockSMSGateway():
            self._cron()
            self._cron()
        self.assertFalse(self._sms)

    # AC 22
    def test_22_channels(self):
        self.company.tracking_sms_enabled = False
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._age_stage(order, minutes=20)
        with self.mockSMSGateway():
            self._cron()
        self.assertFalse(self._sms)
        self.assertEqual(len(self._order_mails(order)), 1)

        self.company.tracking_sms_enabled = True
        no_mail = self.customer.copy({'email': False})
        order2 = self._confirm(self._make_order(self.wh_a, self.p_stock_a, partner=no_mail))
        self._age_stage(order2, minutes=20)
        with self.mockSMSGateway():
            self._cron()
        self.assertSMSIapSent([CUSTOMER_NUMBER])
        self.assertFalse(self._order_mails(order2))

        nobody = self.env['res.partner'].create({'name': 'Client injoignable'})
        order3 = self._confirm(self._make_order(self.wh_a, self.p_stock_a, partner=nobody))
        self._age_stage(order3, minutes=20)
        with self.mockSMSGateway():
            self._cron()
        self.assertFalse(self._sms)
        self.assertEqual(order3.tracking_notified_stage_id, self.s10)
        self.assertTrue(any('client non notifié' in (m.body or '') for m in order3.message_ids))

    def test_22b_no_channel_enabled_sends_nothing(self):
        self.company.write({'tracking_sms_enabled': False, 'tracking_mail_enabled': False})
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._age_stage(order, minutes=20)
        with self.mockSMSGateway():
            self._cron()
        self.assertFalse(self._sms)
        self.assertFalse(self._order_mails(order))
        self.assertEqual(order.tracking_notified_stage_id, self.s10)

    # F1 : une erreur après la mise en file n'envoie rien et ne fait pas avancer le marqueur
    def test_19b_failure_after_sms_sends_nothing_twice(self):
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        self._age_stage(order, minutes=20)
        MailTemplate = type(self.env['mail.template'])
        with self.mockSMSGateway(), \
                patch.object(MailTemplate, 'send_mail', autospec=True, side_effect=Exception("modèle cassé")), \
                self.assertLogs('odoo.addons.sale_order_tracking.models.sale_order', level='ERROR'):
            self._cron()
        self.assertFalse(self._sms, "Rien ne part si la notification échoue")
        self.assertFalse(order.tracking_notified_stage_id)
        with self.mockSMSGateway():
            self._cron()
            self._cron()
        self.assertEqual(len(self._sms), 1, "Une fois corrigé : un seul SMS")
        self.assertEqual(order.tracking_notified_stage_id, self.s10)

    # AC 23
    def test_23_sms_gsm7(self):
        domain = 'luxeoptique.sn'
        base = 'https://' + 'w' * (45 - len('https://') - len('.' + domain) - len('/track/') - 8) + '.' + domain
        self.env['ir.config_parameter'].sudo().set_param('web.base.url', base)
        self.wh_b.name = 'Corniche'
        order = self._confirm(self._make_order(self.wh_b, self.p_stock_b))
        self._validate(self._open(order, self.wh_b, 'PICK'))
        self.assertEqual(order.tracking_stage_id, self.s30)
        self.assertIn('ê', order.tracking_stage_id.name)
        self.assertEqual(len(order.tracking_url), 45)
        default = self.env.ref('sale_order_tracking.sms_template_tracking_default')
        rendered = default._render_field('body', order.ids)[order.id]
        self.assertTrue(_is_gsm7(rendered), rendered)
        SmsTemplate = self.env['sms.template']
        for body in (LUXE_SMS_CONFIRMED, LUXE_SMS_READY):
            text = SmsTemplate._render_template(body, 'sale.order', order.ids)[order.id]
            self.assertTrue(_is_gsm7(text), text)
            self.assertLessEqual(len(text), 160, text)
        ready = SmsTemplate._render_template(LUXE_SMS_READY, 'sale.order', order.ids)[order.id]
        self.assertIn('boutique Corniche', ready)

    # AC 25
    def test_25_delivery_sends_no_immediate_sms(self):
        if 'stock_move_sms_validation' in self.company._fields:
            self.company.stock_move_sms_validation = False
        order = self._confirm(self._make_order(self.wh_a, self.p_stock_a))
        with self.mockSMSGateway():
            self._run_chain_a(order)
        self.assertEqual(order.tracking_stage_id, self.s40)
        self.assertFalse(self._sms, "Aucun SMS à la validation : seul le cron de suivi notifie")
