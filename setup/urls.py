from django.urls import path
from .views import (
    set_default_station,
    delete_station,
    set_print_mode,
    setup_wizard,
    onboarding_wizard,
    setup_tables,
    setup_menu,
    setup_kitchen_stations,
    setup_payment_methods,
    setup_staff,
    reset_staff_password,
    unlock_staff_login,
    toggle_staff_active,
    edit_staff_role,
    edit_staff_outlet,
    edit_pay_rate,
    rename_table,
    aggregator_setup,
    outlet_settings,
    setup_promos,
    promo_create,
    promo_toggle,
    promo_delete,
    promo_update,
    setup_offers,
    offer_create,
    offer_update,
    offer_toggle,
    offer_delete,
    offers_pause_all,
    toggle_aggregator,
    sample_menu,
    checklist_status,
    check_slug_available,
    setup_qr_codes,
    report_subscriptions,
    report_subscription_create,
    report_subscription_toggle,
    report_subscription_delete,
)
from .views.pin_views import clear_staff_pin, my_approval_pin
from .views.core_views import set_station_made_on_send
from .views.printer_views import (
    printer_installer, printer_replace_key, printer_save, printer_setup, printer_test, printer_test_print, printers,
)

urlpatterns = [
    path('', setup_wizard, name='setup_wizard'),
    path('onboard/', onboarding_wizard, name='onboarding_wizard'),
    path('tables/', setup_tables, name='setup_tables'),
    path('qr-codes/', setup_qr_codes, name='setup_qr_codes'),
    path('menu/', setup_menu, name='setup_menu'),
    path('kitchen-stations/', setup_kitchen_stations, name='setup_kitchen_stations'),
    path('payment-methods/', setup_payment_methods, name='setup_payment_methods'),
    path('staff/', setup_staff, name='setup_staff'),
    path('approval-pin/', my_approval_pin, name='my_approval_pin'),
    path('approval-pin/<int:user_id>/clear/', clear_staff_pin, name='clear_staff_pin'),
    path('staff/<int:user_id>/reset-password/', reset_staff_password, name='reset_staff_password'),
    path('staff/<int:user_id>/unlock/', unlock_staff_login, name='unlock_staff_login'),
    path('staff/<int:user_id>/toggle-active/', toggle_staff_active, name='toggle_staff_active'),
    path('staff/<int:user_id>/edit-role/', edit_staff_role, name='edit_staff_role'),
    path('staff/<int:user_id>/edit-outlet/', edit_staff_outlet, name='edit_staff_outlet'),
    path('staff/<int:user_id>/edit-pay-rate/', edit_pay_rate, name='edit_pay_rate'),
    path("set-default-station/<int:station_id>/", set_default_station, name="set-default-station"),
    path('tables/<int:table_id>/rename/', rename_table, name='rename_table'),
    path("aggregators/", aggregator_setup, name="setup_aggregators"),
    path("outlet/", outlet_settings, name="outlet_settings"),
    # Every printer on one page (setup/views/printer_views.py). The old
    # Setup > Printer page redirects here; its test address still works.
    path("printers/", printers, name="setup_printers"),
    path("printers/<int:station_id>/save/", printer_save, name="printer_save"),
    path("printers/<int:station_id>/test/", printer_test, name="printer_test"),
    # The counter PC: its setup file for this restaurant, and a new print key.
    path("printers/pc-setup/", printer_installer, name="printer_installer"),
    path("printers/replace-key/", printer_replace_key, name="printer_replace_key"),
    path("printer/", printer_setup, name="printer_setup"),
    path("printer/test/", printer_test_print, name="printer_test_print"),

    # Promo management
    path("promos/", setup_promos, name="setup_promos"),
    path("promos/create/", promo_create, name="promo_create"),
    path("promos/<int:promo_id>/toggle/", promo_toggle, name="promo_toggle"),
    path("promos/<int:promo_id>/delete/", promo_delete, name="promo_delete"),
    path("promos/<int:promo_id>/update/", promo_update, name="promo_update"),
    path("offers/", setup_offers, name="setup_offers"),
    path("offers/create/", offer_create, name="offer_create"),
    path("offers/<int:offer_id>/edit/", offer_update, name="offer_update"),
    path("offers/<int:offer_id>/toggle/", offer_toggle, name="offer_toggle"),
    path("offers/<int:offer_id>/delete/", offer_delete, name="offer_delete"),
    path("offers/pause-all/", offers_pause_all, name="offers_pause_all"),
    
    # Aggregator quick toggle
    path("aggregators/toggle/", toggle_aggregator, name="toggle_aggregator"),

    # Printer config per station
    path("kitchen-stations/<int:station_id>/delete/", delete_station, name="delete_station"),
    path("kitchen-stations/<int:station_id>/made-on-send/", set_station_made_on_send, name="set_station_made_on_send"),
    path("kitchen-stations/set-mode/<str:mode>/", set_print_mode, name="set_print_mode"),

    # Onboarding helpers
    path("sample-menu/", sample_menu, name="setup_sample_menu"),
    path("checklist/", checklist_status, name="setup_checklist"),
    path("check-slug/", check_slug_available, name="check_slug"),

    # Scheduled report subscriptions
    path("report-subscriptions/", report_subscriptions, name="report_subscriptions"),
    path("report-subscriptions/create/", report_subscription_create, name="report_subscription_create"),
    path("report-subscriptions/<int:subscription_id>/toggle/", report_subscription_toggle, name="report_subscription_toggle"),
    path("report-subscriptions/<int:subscription_id>/delete/", report_subscription_delete, name="report_subscription_delete"),
]