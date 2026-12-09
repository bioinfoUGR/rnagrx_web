"""{% info "key" %}, {{ field|info }} and {% howto "key" %}: in-page help from srnatoolbox/help.py."""
from django import template
from django.forms import BoundField
from django.utils.html import format_html

from ..help import HOWTO, INFO, MANUAL

register = template.Library()


def _info(key: str, label: str = ""):
    entry = INFO.get(key)
    if entry is None:
        return ""
    text, page = entry
    return format_html(
        '<button type="button" class="info-btn" data-help data-bs-title="{}" data-bs-content="{}" '
        'data-manual="{}" aria-label="About {}">i</button>', label, text, MANUAL + page, label or key)


@register.simple_tag
def info(key: str, label: str = ""):
    return _info(key, label)


@register.filter(name="info")
def info_filter(field):
    """The info button of a form field; sRNAde forms use the key prefix "de_"."""
    if not isinstance(field, BoundField):
        return ""
    prefix = getattr(field.form, "help_prefix", "")
    return _info(prefix + field.name, str(field.label or ""))


@register.simple_tag
def howto(key: str, title: str = "How to read this"):
    entry = HOWTO.get(key)
    if entry is None:
        return ""
    text, page = entry
    return format_html('<details class="howto"><summary>{}</summary><p>{} <a href="{}" target="_blank" '
                       'rel="noopener">More in the manual →</a></p></details>', title, text, MANUAL + page)
