from django.contrib import admin

from .models import EmailLog


@admin.register(EmailLog)
class EmailLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'kind', 'to_email', 'subject', 'status')
    list_filter = ('status', 'kind')
    search_fields = ('to_email', 'subject')
    readonly_fields = [field.name for field in EmailLog._meta.fields]
