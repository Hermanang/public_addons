{
    'name': 'Suivi de commande client',
    'version': '18.0.1.1.0',
    'category': 'Sales',
    'summary': "Étapes de suivi côté client, page publique de suivi, recherche et notifications",
    'description': """
Suivi de commande client
========================

Module générique donnant au client final la visibilité sur l'avancement de sa
commande, sans action supplémentaire des équipes :

* Étapes client configurables par société, déduites des validations Odoo
  existantes (confirmation, types d'opération validés, arrivée à un emplacement
  de retrait client, livraison client, étape manuelle) ;
* Page publique de suivi ``/track/<code>`` autonome (hors site et portail : aucun
  menu, compte, prix ni document), en-têtes de sécurité stricts ;
* Recherche ``/track`` (code de suivi, ou n° de commande + téléphone/email) avec
  limitation des tentatives par adresse IP ;
* Notifications SMS et email différées et anti-rafale (une seule notification
  pour la dernière étape atteinte) ;
* Alertes de retard internes (activités) et filtre « Suivis en retard » ;
* Code de suivi imprimé sur le bon de commande.

Les textes SMS doivent rester en alphabet GSM-7 (pas de ê, â, î, ô, û, ç) pour
tenir en un seul segment de 160 caractères.
    """,
    'author': 'Otiten',
    'website': 'https://www.otiten.com',
    'license': 'LGPL-3',
    'depends': ['sale_stock', 'mail', 'sms'],
    'data': [
        'security/ir.model.access.csv',
        'data/sms_template_data.xml',
        'data/mail_template_data.xml',
        'data/sale_order_tracking_stage_data.xml',
        'data/ir_cron_data.xml',
        'views/stock_location_views.xml',
        'views/sale_order_tracking_stage_views.xml',
        'views/sale_order_views.xml',
        'views/res_config_settings_views.xml',
        'views/tracking_templates.xml',
        'report/sale_order_report.xml',
    ],
    'post_init_hook': '_post_init_tracking_backfill',
    'installable': True,
    'application': False,
    'auto_install': False,
}
