import base64
import re
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, tagged
from odoo.tools import config

from .common import TrackingTopologyMixin


@tagged('post_install', '-at_install', 'sale_order_tracking')
class TestTrackingPage(TrackingTopologyMixin, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_tracking_topology()
        cls.order = cls.env['sale.order'].create({
            'partner_id': cls.customer.id,
            'warehouse_id': cls.wh_a.id,
            'user_id': cls.salesman.id,
            'order_line': [(0, 0, {'product_id': cls.p_stock_a.id, 'product_uom_qty': 1})],
        })
        cls.order.action_confirm()

    def setUp(self):
        super().setUp()
        self.env['sale.order.tracking.search.log'].sudo().search([]).unlink()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _csrf(self, url='/track'):
        res = self.url_open(url)
        self.assertEqual(res.status_code, 200)
        return re.search(r'name="csrf_token" value="([^"]+)"', res.text).group(1)

    def _post(self, data, mode='code', headers=None):
        payload = dict(data, csrf_token=self._csrf('/track?mode=%s' % mode), mode=mode)
        return self.url_open('/track?mode=%s' % mode, data=payload, allow_redirects=False, headers=headers)

    def _assert_redirect_to_order(self, res, order=None):
        order = order or self.order
        self.assertEqual(res.status_code, 303, res.text[:500] if res.status_code == 200 else '')
        self.assertTrue(res.headers['Location'].endswith('/track/%s' % order.tracking_code))

    def _assert_generic_error(self, res, status=200):
        self.assertEqual(res.status_code, status)
        self.assertIn('Aucune commande ne correspond', res.text)

    def _assert_isolated(self, res):
        """Page autonome : en-têtes stricts, aucune porte vers le site, le portail ou un document."""
        headers = res.headers
        self.assertIn("default-src 'none'", headers['Content-Security-Policy'])
        self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
        self.assertEqual(headers['Referrer-Policy'], 'no-referrer')
        self.assertIn('no-store', headers['Cache-Control'])
        self.assertIn('noindex', headers['X-Robots-Tag'])
        html = res.text
        for forbidden in ('/my', '/web/login', 'access_token', '/shop', 'o_portal',
                          '/report/', 'report_type', '/website/'):
            self.assertNotIn(forbidden, html, forbidden)
        # Seul script admis : le fichier du module, jamais de script en ligne.
        self.assertIn("script-src 'self'", headers['Content-Security-Policy'])
        self.assertNotIn('unsafe-inline', headers['Content-Security-Policy'])
        for tag in re.findall(r'<script\b[^>]*>.*?</script>|<script\b[^>]*/>', html, re.S):
            self.assertRegex(tag, r'^<script src="/sale_order_tracking/static/src/js/[a-z_]+\.js"', tag)
            self.assertNotRegex(tag, r'>\s*\S+\s*</script>', "Aucun script en ligne")
        hrefs = set(re.findall(r'href="([^"]+)"', html))
        allowed = ('/track', '/sale_order_tracking/static/', 'https://fonts.', 'tel:', 'https://maps.', 'data:,')
        self.assertFalse({h for h in hrefs if not h.startswith(allowed)}, "Lien inattendu sur la page")

    # ------------------------------------------------------------------
    # AC 26 — page de suivi
    # ------------------------------------------------------------------

    def test_26_status_page(self):
        self._validate(self._open(self.order, self.wh_a, 'PICK'))
        self.assertEqual(self.order.tracking_stage_id, self.s20)
        res = self.url_open('/track/%s' % self.order.tracking_code)
        self.assertEqual(res.status_code, 200)
        self._assert_isolated(res)
        html = res.text
        self.assertIn('<h1>%s</h1>' % self.s20.name, html)
        self.assertIn(self.s20.description.replace("'", "&#39;"), html)
        self.assertIn('timeline__item--done', html)
        self.assertRegex(html, r'timeline__item--current"\s+aria-current="step"')
        self.assertIn('timeline__item--upcoming', html)
        self.assertIn(self.order.tracking_code_display, html)
        self.assertIn(self.order.name, html)
        # Aucune donnée commerciale ni personnelle.
        self.assertNotIn(self.customer.name, html)
        self.assertNotIn(self.p_stock_a.name, html)
        self.assertNotIn('pickup-card', html)

    def test_26b_pickup_card(self):
        self.pickup_a.write({'customer_pickup_phone': '+221 33 800 00 00',
                             'customer_pickup_map_url': 'https://maps.app.goo.gl/abc'})
        self._run_chain_a(self.order, until='PACK')
        self.assertEqual(self.order.tracking_stage_id, self.s30)
        res = self.url_open('/track/%s' % self.order.tracking_code)
        self._assert_isolated(res)
        html = res.text
        self.assertIn('pickup-card', html)
        self.assertIn(self.wh_a.name, html)
        self.assertIn('Atelier A · 9h-19h', html)
        self.assertIn('href="tel:+221338000000"', html)
        self.assertIn('href="https://maps.app.goo.gl/abc"', html)
        # Un lien d'itinéraire non https n'est jamais rendu.
        self.pickup_a.customer_pickup_map_url = 'javascript:alert(1)'
        self.assertNotIn('javascript:', self.url_open('/track/%s' % self.order.tracking_code).text)

    def test_26c_delivered(self):
        self._run_chain_a(self.order)
        self.assertEqual(self.order.tracking_stage_id, self.s40)
        html = self.url_open('/track/%s' % self.order.tracking_code).text
        self.assertIn('Merci de votre confiance', html)
        self.assertNotIn('timeline__item--upcoming', html)

    def test_26j_progress_ring_and_icons(self):
        """Maquette v4 : anneau d'avancement et icône par étape, dessinés côté serveur."""
        # Icône proposée selon le déclencheur, modifiable ensuite.
        self.assertEqual((self.s10.icon, self.s20.icon, self.s30.icon, self.s40.icon),
                         ('check', 'tool', 'bag', 'check_circle'))
        order = self._confirm(self._make_order(self.wh_a, [self.p_stock_a]))
        self._validate(self._open(order, self.wh_a, 'PICK'))
        steps = order._tracking_get_public_values()['timeline']
        position = [step['state'] for step in steps].index('current') + 1
        progress = order._tracking_get_public_values()['progress']
        self.assertEqual(progress['label'], 'ÉTAPE %s/%s' % (position, len(steps)))
        self.assertEqual(progress['icon'], 'tool')
        self.assertGreater(float(progress['dashoffset']), 0)
        html = self.url_open('/track/%s' % order.tracking_code).text
        self.assertIn('class="ring"', html)
        self.assertIn('ÉTAPE %s/%s' % (position, len(steps)), html)
        self.assertIn('stroke-dashoffset="%s"' % progress['dashoffset'], html)
        self.assertNotIn(' style=', html, "Aucun style en ligne (CSP)")

        self.s40.icon = 'glasses'
        for code in ('PACK', 'OUT'):
            self._validate(self._open(order, self.wh_a, code))
        progress = order._tracking_get_public_values()['progress']
        self.assertEqual((progress['label'], progress['icon'], progress['dashoffset']),
                         ('TERMINÉ', 'glasses', '0.00'))
        html = self.url_open('/track/%s' % order.tracking_code).text
        self.assertIn('TERMINÉ', html)
        self.assertIn('hero--nobody', html, "Commande remise : anneau sur la ligne du titre")

    def test_26k_search_emblem(self):
        """Page de recherche : emblème décoratif (icône de la dernière étape), sans étape."""
        company = self.order.company_id
        company.write({'tracking_search_title': 'Vos lunettes prennent forme',
                       'tracking_search_text': 'Suivez chaque étape.'})
        self.s40.icon = 'glasses'
        html = self.url_open('/track').text
        self.assertIn('ring--emblem', html)
        self.assertIn('<circle cx="6" cy="15" r="4">', html, "Icône lunettes de la dernière étape")
        self.assertNotIn('ÉTAPE', html)
        self.assertIn('Vos lunettes prennent forme', html)
        self.assertIn('Suivez chaque étape.', html)
        self.assertNotIn(' style=', html, "Aucun style en ligne (CSP)")

    def test_26f_public_access_expires_after_delivery(self):
        self._run_chain_a(self.order)
        self.assertEqual(self.order.tracking_stage_id.trigger_type, 'delivered')
        company = self.order.company_id
        company.tracking_public_days = 30
        code = self.order.tracking_code
        partner_phone = '771234567'

        self.order.tracking_stage_date = fields.Datetime.now() - timedelta(days=29)
        self.assertEqual(self.url_open('/track/%s' % code, allow_redirects=False).status_code, 200)

        self.order.tracking_stage_date = fields.Datetime.now() - timedelta(days=31)
        # Même réponse qu'un code inconnu : aucune indication que la commande existe.
        self._assert_generic_error(self.url_open('/track/%s' % code, allow_redirects=False), status=404)
        self.env['sale.order.tracking.search.log'].sudo().search([]).unlink()
        self._assert_generic_error(self._post({'code': code}))
        self.env['sale.order.tracking.search.log'].sudo().search([]).unlink()
        self._assert_generic_error(self._post({'order_name': self.order.name, 'contact': partner_phone}, mode='order'))

        company.tracking_public_days = 60
        self.assertEqual(self.url_open('/track/%s' % code, allow_redirects=False).status_code, 200,
                         "Délai réglable par société")

    def test_26g_public_access_expires_after_inactivity(self):
        company = self.order.company_id
        company.write({'tracking_public_days': 30, 'tracking_inactive_days': 90})
        code = self.order.tracking_code
        self.assertNotEqual(self.order.tracking_stage_id.trigger_type, 'delivered')

        # Commande en cours depuis longtemps mais encore active : toujours suivie.
        self.order.tracking_stage_date = fields.Datetime.now() - timedelta(days=89)
        self.assertEqual(self.url_open('/track/%s' % code, allow_redirects=False).status_code, 200)

        # Aucune étape depuis plus de 90 jours (opérations jamais validées) : plus publique.
        self.order.tracking_stage_date = fields.Datetime.now() - timedelta(days=91)
        self._assert_generic_error(self.url_open('/track/%s' % code, allow_redirects=False), status=404)

        company.tracking_inactive_days = 120
        self.assertEqual(self.url_open('/track/%s' % code, allow_redirects=False).status_code, 200)

    def test_26h_expiry_settings_are_consistent(self):
        company = self.order.company_id
        with self.assertRaises(ValidationError):
            company.write({'tracking_public_days': 0})
        with self.assertRaises(ValidationError):
            company.write({'tracking_public_days': 30, 'tracking_inactive_days': 20})

    def test_26d_values_are_plain(self):
        values = self.order._tracking_get_public_values()

        def walk(value):
            if isinstance(value, dict):
                for item in value.values():
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)
            else:
                self.assertIsInstance(value, (str, bool, type(None)), "Aucun enregistrement transmis")
        walk(values)

    def test_26e_header_band_logo(self):
        company = self.order.company_id
        url = '/track/%s' % self.order.tracking_code
        company.tracking_logo = False
        html = self.url_open(url).text
        self.assertIn('class="header-band"', html)
        self.assertIn('header-band__name', html, "Sans logo : nom de la société dans le bandeau")
        self.assertEqual(self.url_open('/track/logo/%s' % company.id).status_code, 404)

        png = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk'
               '+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')
        company.tracking_logo = png
        logo_src = 'src="/track/logo/%s"' % company.id
        for res in (self.url_open(url), self.url_open('/track')):
            self.assertIn(logo_src, res.text)
            self._assert_isolated(res)
        res = self.url_open('/track/logo/%s' % company.id)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers['Content-Type'], 'image/png')
        self.assertEqual(res.content, base64.b64decode(png))
        self.assertEqual(self.url_open('/track/logo/999999').status_code, 404)

        # Un SVG est un document actif : jamais servi par la page publique.
        company.tracking_logo = base64.b64encode(
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
        self.assertEqual(self.url_open('/track/logo/%s' % company.id).status_code, 404)
        self.assertNotIn('<img', self.url_open(url).text)

    def test_26i_public_tracking_url(self):
        """Sous-domaine dédié : seuls les liens de suivi changent d'adresse."""
        company = self.order.company_id
        code = self.order.tracking_code
        erp_url = self.order.get_base_url()
        company.tracking_public_url = False
        self.assertEqual(self.order.tracking_url, '%s/track/%s' % (erp_url, code))

        company.tracking_public_url = 'https://suivi.example.com/'
        self.assertEqual(self.order.tracking_base_url, 'https://suivi.example.com')
        self.assertEqual(self.order.tracking_url, 'https://suivi.example.com/track/%s' % code)
        self.assertEqual(self.order.get_base_url(), erp_url, "Les autres liens restent sur l'ERP")

        company.tracking_logo = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk'
                                 '+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')
        template = self.env.ref('sale_order_tracking.mail_template_tracking_default')
        body = str(template._render_field('body_html', self.order.ids)[self.order.id])
        self.assertIn('https://suivi.example.com/track/logo/%s' % company.id, body)
        self.assertIn('https://suivi.example.com/track/%s' % code, body)

        for bad in ('suivi.example.com', 'https://suivi.example.com/track', 'javascript:alert(1)',
                    'https://suivi example.com'):
            with self.assertRaises(ValidationError, msg=bad):
                company.write({'tracking_public_url': bad})

    # ------------------------------------------------------------------
    # AC 27 — lien direct
    # ------------------------------------------------------------------

    def test_27_direct_link(self):
        code = self.order.tracking_code
        res = self.url_open('/track/%s-%s' % (code[:4].lower(), code[4:].lower()), allow_redirects=False)
        self.assertEqual(res.status_code, 200, "Affichage direct, sans redirection")
        self.assertIn(self.order.tracking_code_display, res.text)

        res = self.url_open('/track/ZZZZZZZZ', allow_redirects=False)
        self._assert_generic_error(res, status=404)
        self._assert_isolated(res)
        self.assertEqual(self.env['sale.order.tracking.search.log'].sudo().search_count([]), 1)

    def test_27b_embedded_link_is_ignored(self):
        res = self.url_open('/track/ZZZZZZZZ', allow_redirects=False, headers={'Sec-Fetch-Dest': 'image'})
        self.assertEqual(res.status_code, 204)
        self.assertFalse(self.env['sale.order.tracking.search.log'].sudo().search_count([]),
                         "Une ressource embarquée ne consomme pas les tentatives")
        res = self.url_open('/track/%s' % self.order.tracking_code, allow_redirects=False,
                            headers={'Sec-Fetch-Dest': 'document'})
        self.assertEqual(res.status_code, 200)

    def test_27c_old_routes_are_gone(self):
        self.assertEqual(self.url_open('/suivi/%s' % self.order.tracking_code).status_code, 404)

    def test_27d_search_page_isolated(self):
        for url in ('/track', '/track?mode=order'):
            res = self.url_open(url)
            self.assertEqual(res.status_code, 200)
            self._assert_isolated(res)
        html = self.url_open('/track').text
        self.assertIn('tracking_code_input.js', html, "Mise en forme du code (XXXX-XXXX)")
        self.assertIn('maxlength="9"', html)
        self.assertIn('pattern="[A-Za-z0-9]{4}-?[A-Za-z0-9]{4}"', html)
        self.assertNotIn('tracking_code_input.js', self.url_open('/track?mode=order').text)
        self.assertNotIn('<script', self.url_open('/track/%s' % self.order.tracking_code).text)

    # ------------------------------------------------------------------
    # AC 28 / 29 — recherche
    # ------------------------------------------------------------------

    def test_28_search_by_code(self):
        code = self.order.tracking_code
        res = self._post({'code': ' %s - %s ' % (code[:4].lower(), code[4:].lower())})
        self._assert_redirect_to_order(res)

    def test_29_search_by_order_and_contact(self):
        name = self.order.name
        for contact in ('771234567', '77 123 45 67', '+221771234567', 'CLIENT@ex.sn'):
            self.env['sale.order.tracking.search.log'].sudo().search([]).unlink()
            res = self._post({'order_name': name.lower(), 'contact': contact}, mode='order')
            self._assert_redirect_to_order(res)
        for data in ({'order_name': name, 'contact': ''}, {'order_name': name, 'contact': '770000000'},
                     {'order_name': name, 'contact': 'autre@ex.sn'}):
            self.env['sale.order.tracking.search.log'].sudo().search([]).unlink()
            self._assert_generic_error(self._post(data, mode='order'))

    # ------------------------------------------------------------------
    # AC 30 — limitation
    # ------------------------------------------------------------------

    def test_30_rate_limit(self):
        for _i in range(5):
            self._assert_generic_error(self._post({'code': 'ZZZZ-ZZZZ'}))
        res = self._post({'code': self.order.tracking_code})
        self.assertEqual(res.status_code, 429)
        self.assertIn('Trop de tentatives', res.text)
        res = self.url_open('/track/%s' % self.order.tracking_code)
        self.assertEqual(res.status_code, 429, "Le lien direct est aussi limité")
        # Fenêtre expirée : la recherche refonctionne.
        logs = self.env['sale.order.tracking.search.log'].sudo().search([])
        self.env.cr.execute("UPDATE sale_order_tracking_search_log SET create_date = %s WHERE id IN %s",
                            (fields.Datetime.now() - timedelta(minutes=16), tuple(logs.ids)))
        logs.invalidate_recordset(['create_date'])
        self._assert_redirect_to_order(self._post({'code': self.order.tracking_code}))

    # ------------------------------------------------------------------
    # AC 31 — états
    # ------------------------------------------------------------------

    def test_31_only_confirmed_orders(self):
        code = self.order.tracking_code
        self.order.with_context(disable_cancel_warning=True).action_cancel()
        self._assert_generic_error(self._post({'code': code}))
        self._assert_generic_error(self._post({'order_name': self.order.name, 'contact': '771234567'}, mode='order'))
        quotation = self._make_order(self.wh_a, self.p_stock_a)
        self._assert_generic_error(self._post({'order_name': quotation.name, 'contact': '771234567'}, mode='order'))

    # ------------------------------------------------------------------
    # AC 33 — IP derrière proxy
    # ------------------------------------------------------------------

    def test_33_rate_limit_per_forwarded_ip(self):
        def headers(ip):
            return {'X-Forwarded-Host': 'suivi.example.com', 'X-Forwarded-For': ip, 'X-Forwarded-Proto': 'http'}
        with patch.dict(config.options, {'proxy_mode': True}):
            for _i in range(5):
                self._assert_generic_error(self._post({'code': 'ZZZZ-ZZZZ'}, headers=headers('10.0.0.1')))
            res = self._post({'code': self.order.tracking_code}, headers=headers('10.0.0.1'))
            self.assertIn('Trop de tentatives', res.text)
            res = self._post({'code': self.order.tracking_code}, headers=headers('10.0.0.2'))
            self.assertEqual(res.status_code, 303)
        ips = set(self.env['sale.order.tracking.search.log'].sudo().search([]).mapped('ip'))
        self.assertEqual(ips, {'10.0.0.1'})
