"""Eksport kolekcji do CSV (Excel/LibreOffice, separator „;”) i XLSX."""
import csv
import io
from decimal import Decimal
from functools import reduce
from operator import or_

from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.utils import timezone

from .collections_meta import BY_KEY
from .models import Loan

SKIP_FIELDS = {'id'}


def export_columns(model):
    return [f for f in model._meta.concrete_fields if f.name not in SKIP_FIELDS]


def cell_value(obj, field, for_csv):
    if field.choices:
        value = getattr(obj, f'get_{field.name}_display')()
    else:
        value = getattr(obj, field.attname)
    if isinstance(field, models.FileField):
        return value.name if value else ''
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'tak' if value else 'nie'
    if hasattr(value, 'tzinfo') and getattr(value, 'tzinfo', None) is not None:
        value = timezone.localtime(value).replace(tzinfo=None)
    if for_csv:
        if isinstance(value, Decimal):
            return str(value).replace('.', ',')
        if hasattr(value, 'strftime'):
            return value.strftime('%Y-%m-%d %H:%M') if hasattr(value, 'hour') else value.strftime('%Y-%m-%d')
    return value


def export_rows(collection, queryset, for_csv):
    model = collection['model']
    fields = export_columns(model)
    header = ['Numer katalogowy'] + [str(f.verbose_name) for f in fields] + ['Wypożyczone komu', 'Od kiedy']
    ct = ContentType.objects.get_for_model(model)
    active_loans = {l.object_id: l for l in Loan.objects.filter(content_type=ct, returned_on__isnull=True)}
    rows = []
    for obj in queryset:
        loan = active_loans.get(obj.pk)
        row = [f"{collection['prefix']}-{obj.pk:04d}"] + [cell_value(obj, f, for_csv) for f in fields]
        if loan:
            row += [loan.borrower, loan.lent_on.strftime('%Y-%m-%d') if for_csv else loan.lent_on]
        else:
            row += ['', '']
        rows.append(row)
    return header, rows


@login_required
def collection_export(request, key, fmt):
    collection = BY_KEY.get(key)
    if not collection or fmt not in ('csv', 'xlsx'):
        raise Http404
    queryset = collection['model'].objects.all()
    query = request.GET.get('q', '').strip()
    if query:
        queryset = queryset.filter(reduce(or_, (Q(**{f'{name}__icontains': query}) for name in collection['search'])))

    stamp = timezone.localdate().strftime('%Y-%m-%d')
    filename = f"kolekcja_{key}_{stamp}.{fmt}"

    if fmt == 'csv':
        header, rows = export_rows(collection, queryset, for_csv=True)
        buffer = io.StringIO()
        buffer.write('﻿')  # BOM — Excel poprawnie odczyta polskie znaki
        writer = csv.writer(buffer, delimiter=';')
        writer.writerow(header)
        writer.writerows(rows)
        response = HttpResponse(buffer.getvalue(), content_type='text/csv; charset=utf-8')
    else:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter

        header, rows = export_rows(collection, queryset, for_csv=False)
        wb = Workbook()
        ws = wb.active
        ws.title = collection['name'][:31]
        ws.append(header)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append(row)
        ws.freeze_panes = 'B2'
        ws.auto_filter.ref = ws.dimensions
        for idx, title in enumerate(header, start=1):
            width = max([len(str(title))] + [len(str(r[idx - 1])) for r in rows[:300]])
            ws.column_dimensions[get_column_letter(idx)].width = min(max(10, width + 2), 60)
        out = io.BytesIO()
        wb.save(out)
        response = HttpResponse(out.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
