from django import template
import re

register = template.Library()

@register.filter(name='add_class')
def add_class(field, css_class):
    if hasattr(field, 'field'):  # Ensure it's a form field
        return field.as_widget(attrs={'class': css_class})
    return field

@register.filter
def add_base_target(html_content):
    """
    Injects <base target="_blank"> into HTML email content so all links
    open in a new tab instead of loading inside the iframe.
    Also rewrites any existing <base> tags to use target="_blank".
    """
    if not html_content:
        return html_content

    # If there's already a <base> tag, just add/overwrite the target attribute
    if re.search(r'<base\b', html_content, re.IGNORECASE):
        html_content = re.sub(
            r'<base\b([^>]*)>',
            lambda m: f'<base{m.group(1)} target="_blank">'.replace('target="[^"]*"', 'target="_blank"'),
            html_content,
            flags=re.IGNORECASE
        )
        return html_content

    # Inject after <head> if present
    if re.search(r'<head\b', html_content, re.IGNORECASE):
        return re.sub(
            r'(<head\b[^>]*>)',
            r'\1<base target="_blank">',
            html_content,
            count=1,
            flags=re.IGNORECASE
        )

    # Inject after <html> if present but no <head>
    if re.search(r'<html\b', html_content, re.IGNORECASE):
        return re.sub(
            r'(<html\b[^>]*>)',
            r'\1<base target="_blank">',
            html_content,
            count=1,
            flags=re.IGNORECASE
        )

    # Fallback: prepend the base tag
    return '<base target="_blank">' + html_content