from django.urls import path
from . import views

urlpatterns = [
    # Dashboard główny
    path('', views.budget_dashboard, name='budget_dashboard'),

    # Transakcje
    path('transakcje/', views.transaction_list, name='transaction_list'),
    path('transakcje/dodaj/', views.transaction_create, name='transaction_create'),
    path('transakcje/<int:pk>/edytuj/', views.transaction_edit, name='transaction_edit'),
    path('transakcje/<int:pk>/usun/', views.transaction_delete, name='transaction_delete'),
    path('transakcje/import/', views.import_csv_view, name='import_csv'),
    path('transakcje/import/zatwierdz/', views.import_csv_confirm, name='import_csv_confirm'),

    # Konta i portfele
    path('konta/', views.account_list, name='account_list'),
    path('konta/dodaj/', views.account_create, name='account_create'),
    path('konta/<int:pk>/edytuj/', views.account_edit, name='account_edit'),
    path('konta/<int:pk>/usun/', views.account_delete, name='account_delete'),

    # Ustawienia, limity i kategorie
    path('ustawienia/', views.budget_settings, name='budget_settings'),
    path('kategorie/dodaj/', views.category_create, name='category_create'),
    path('kategorie/<int:pk>/usun/', views.category_delete, name='category_delete'),
    path('limity/zapisz/', views.budget_goal_save, name='budget_goal_save'),
    path('limity/<int:pk>/usun/', views.budget_goal_delete, name='budget_goal_delete'),

    # Płatności cykliczne
    path('platnosci-stale/dodaj/', views.recurring_payment_create, name='recurring_payment_create'),
    path('platnosci-stale/<int:pk>/oplac/', views.recurring_payment_toggle_paid, name='recurring_payment_toggle_paid'),
    path('platnosci-stale/<int:pk>/usun/', views.recurring_payment_delete, name='recurring_payment_delete'),

    # Planowane pensje & Przychody
    path('pensje/', views.planned_income_list, name='planned_income_list'),
    path('pensje/dodaj/', views.planned_income_create, name='planned_income_create'),
    path('pensje/<int:pk>/edytuj/', views.planned_income_edit, name='planned_income_edit'),
    path('pensje/<int:pk>/usun/', views.planned_income_delete, name='planned_income_delete'),
    path('pensje/<int:pk>/wplyw/', views.planned_income_toggle_received, name='planned_income_toggle_received'),

    # Zbiorcze zapisywanie i kopiowanie budżetu
    path('budzet/zapisz-zbiorczo/', views.budget_bulk_save, name='budget_bulk_save'),
    path('budzet/kopiuj-poprzedni/', views.budget_copy_previous_month, name='budget_copy_previous_month'),

    # Planowane wydatki & Cele zakupowe (Wishlist)
    path('planowane/', views.planned_expense_list, name='planned_expense_list'),
    path('planowane/dodaj/', views.planned_expense_create, name='planned_expense_create'),
    path('planowane/<int:pk>/edytuj/', views.planned_expense_edit, name='planned_expense_edit'),
    path('planowane/<int:pk>/usun/', views.planned_expense_delete, name='planned_expense_delete'),
    path('planowane/<int:pk>/zrealizuj/', views.planned_expense_fulfill, name='planned_expense_fulfill'),
]
