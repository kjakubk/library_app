from django.contrib import admin
from .models import Porcelain, VideoGame,VinylRecord,BoardGame,Book

admin.site.register(Porcelain)
admin.site.register(VideoGame)
admin.site.register(Book)
admin.site.register(VinylRecord)
admin.site.register(BoardGame)
from .models import Loan


@admin.register(Loan)
class LoanAdmin(admin.ModelAdmin):
    list_display = ('item', 'borrower', 'lent_on', 'due_on', 'returned_on')
    list_filter = ('returned_on', 'content_type')
    search_fields = ('borrower', 'notes')

from .models import Valuation, WishlistItem

admin.site.register(WishlistItem)


@admin.register(Valuation)
class ValuationAdmin(admin.ModelAdmin):
    list_display = ('item', 'estimate', 'confidence', 'status', 'cost_usd', 'created_at')
    list_filter = ('status', 'confidence', 'content_type')
