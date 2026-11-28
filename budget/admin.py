from django.contrib import admin
from .models import (
    Account, Category, Transaction, MonthlyBudget,
    RecurringPayment, PlannedExpense, PlannedIncome
)


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ('name', 'account_type', 'initial_balance', 'currency', 'is_active', 'created_at')
    list_filter = ('account_type', 'is_active', 'currency')
    search_fields = ('name', 'notes')


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('icon', 'name', 'category_type', 'color', 'is_default', 'order')
    list_filter = ('category_type', 'is_default')
    search_fields = ('name',)
    list_editable = ('order',)


@admin.register(Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ('date', 'title', 'transaction_type', 'amount', 'account', 'destination_account', 'category', 'created_at')
    list_filter = ('transaction_type', 'account', 'category', 'date')
    search_fields = ('title', 'notes')
    date_hierarchy = 'date'


@admin.register(MonthlyBudget)
class MonthlyBudgetAdmin(admin.ModelAdmin):
    list_display = ('category', 'year', 'month', 'amount_limit', 'created_at')
    list_filter = ('year', 'month', 'category')


@admin.register(RecurringPayment)
class RecurringPaymentAdmin(admin.ModelAdmin):
    list_display = ('title', 'amount', 'category', 'account', 'frequency', 'due_day', 'is_active', 'last_paid_date')
    list_filter = ('frequency', 'is_active', 'account')
    search_fields = ('title', 'notes')


@admin.register(PlannedExpense)
class PlannedExpenseAdmin(admin.ModelAdmin):
    list_display = ('title', 'estimated_amount', 'category', 'priority', 'status', 'target_date', 'saved_amount', 'created_at')
    list_filter = ('status', 'priority', 'category')
    search_fields = ('title', 'notes', 'url')


@admin.register(PlannedIncome)
class PlannedIncomeAdmin(admin.ModelAdmin):
    list_display = ('title', 'person', 'amount', 'year', 'month', 'is_received', 'created_at')
    list_filter = ('year', 'month', 'person', 'is_received')
    search_fields = ('title', 'notes')



from .models import RecurringPaymentOccurrence

admin.site.register(RecurringPaymentOccurrence)
