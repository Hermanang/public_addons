from odoo import http
from odoo.http import request

# Page autonome : aucun gabarit site ou portail, aucun script en ligne ; seules ses propres
# ressources (et la police) sont autorisées.
SECURITY_HEADERS = {
    'Content-Security-Policy': (
        "default-src 'none'; "
        # Uniquement le fichier du module (mise en forme du code de suivi) : aucun script en ligne.
        "script-src 'self'; "
        "style-src 'self' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; "
        "img-src 'self' data:; "
        "form-action 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'none'"
    ),
    'X-Frame-Options': 'DENY',
    'X-Content-Type-Options': 'nosniff',
    # Le code de suivi est dans l'URL : il ne doit fuiter ni vers un autre site, ni en cache.
    'Referrer-Policy': 'no-referrer',
    'Cache-Control': 'no-store',
    'X-Robots-Tag': 'noindex, nofollow',
}


class OrderTrackingController(http.Controller):

    # ------------------------------------------------------------------
    # Routes
    # ------------------------------------------------------------------

    @http.route('/track', type='http', auth='public', sitemap=False, methods=['GET', 'POST'])
    def tracking_search(self, **post):
        mode = 'order' if post.get('mode') == 'order' else 'code'
        values = {'mode': mode, 'error': False, 'rate_limited': False, 'order_name': ''}
        if request.httprequest.method != 'POST':
            return self._tracking_render_search(values)

        values['order_name'] = (post.get('order_name') or '').strip()[:64]
        ip = self._tracking_client_ip()
        SearchLog = request.env['sale.order.tracking.search.log'].sudo()
        if SearchLog._tracking_is_rate_limited(ip, request.env.company):
            values['rate_limited'] = True
            return self._tracking_render_search(values, status=429)
        # Pas de captcha en V1 (#10) : la protection repose sur la limitation par IP.
        order = self._tracking_find_order(post, mode)
        if order:
            # Post/Redirect/Get : l'URL finale est le lien de suivi, partageable et rechargeable.
            return request.redirect('/track/%s' % order.tracking_code, code=303)
        SearchLog._tracking_log_failure(ip)
        values['error'] = True
        return self._tracking_render_search(values)

    @http.route('/track/<string:code>', type='http', auth='public', sitemap=False, methods=['GET'])
    def tracking_page(self, code, **kwargs):
        # Un lien SMS/email est une navigation (Sec-Fetch-Dest: document). Une ressource
        # embarquée par un site tiers (<img src=…/track/XXXX>) ne doit ni chercher ni
        # consommer les tentatives du visiteur.
        fetch_dest = request.httprequest.headers.get('Sec-Fetch-Dest')
        if fetch_dest and fetch_dest not in ('document', 'iframe'):
            return request.make_response('', headers=list(SECURITY_HEADERS.items()), status=204)
        values = {'mode': 'code', 'error': False, 'rate_limited': False, 'order_name': ''}
        ip = self._tracking_client_ip()
        SearchLog = request.env['sale.order.tracking.search.log'].sudo()
        if SearchLog._tracking_is_rate_limited(ip, request.env.company):
            values['rate_limited'] = True
            return self._tracking_render_search(values, status=429)
        order = self._tracking_find_by_code(code)
        if not order:
            SearchLog._tracking_log_failure(ip)
            values['error'] = True
            return self._tracking_render_search(values, status=404)
        tracking = order._tracking_get_public_values()
        return self._tracking_render('sale_order_tracking.tracking_status_page', {'tracking': tracking})

    @http.route('/track/logo/<int:company_id>', type='http', auth='public', sitemap=False, methods=['GET'])
    def tracking_logo(self, company_id, **kwargs):
        # Logo du bandeau (page et emails) : image publique de la société, rien d'autre.
        company = request.env['res.company'].sudo().browse(company_id).exists()
        content, mimetype = company._tracking_logo_content() if company else (False, False)
        if not content:
            return request.not_found()
        return request.make_response(content, headers=[
            ('Content-Type', mimetype),
            ('Content-Length', str(len(content))),
            ('X-Content-Type-Options', 'nosniff'),
            ('Cache-Control', 'public, max-age=86400'),
        ])

    # ------------------------------------------------------------------
    # Rendu
    # ------------------------------------------------------------------

    def _tracking_render_search(self, values, status=200):
        company = request.env.company
        # Emblème décoratif (aucune commande identifiée) : icône de la dernière étape.
        last_stage = request.env['sale.order.tracking.stage'].sudo()._get_tracking_stages(company)[-1:]
        values = dict(
            values, company_name=company.name, company_logo=company._tracking_logo_url(),
            csrf_token=request.csrf_token(),
            emblem_icon=last_stage.icon or 'check_circle',
            search_title=company.tracking_search_title or False,
            search_text=company.tracking_search_text or False,
        )
        return self._tracking_render('sale_order_tracking.tracking_search_page', values, status=status)

    def _tracking_render(self, template, values, status=200):
        html = request.env['ir.ui.view'].sudo()._render_template(template, values)
        return request.make_response(html, headers=list(SECURITY_HEADERS.items()), status=status)

    # ------------------------------------------------------------------
    # Recherche
    # ------------------------------------------------------------------

    def _tracking_client_ip(self):
        # Derrière un proxy, ``remote_addr`` n'est fiable qu'avec proxy_mode + X-Forwarded-* (F2).
        return request.httprequest.remote_addr or 'unknown'

    def _tracking_find_by_code(self, raw_code):
        return request.env['sale.order'].sudo()._tracking_find_by_code(raw_code)

    def _tracking_find_order(self, post, mode='code'):
        Order = request.env['sale.order'].sudo()
        if mode == 'code':
            return Order._tracking_find_by_code(post.get('code'))
        return Order._tracking_find_by_name_contact(post.get('order_name'), post.get('contact'))
