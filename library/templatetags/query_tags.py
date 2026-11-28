from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def query_with(context, **changes):
    """Aktualny adres GET z podmienionymi parametrami, np. {% query_with page=2 %}.

    Wartość None albo '' usuwa parametr. Zmiana czegokolwiek poza stroną wraca do strony 1.
    """
    request = context['request']
    params = request.GET.copy()
    if 'page' not in changes:
        params.pop('page', None)
    for key, value in changes.items():
        if value is None or value == '':
            params.pop(key, None)
        else:
            params[key] = value
    encoded = params.urlencode()
    return f'?{encoded}' if encoded else '?'
