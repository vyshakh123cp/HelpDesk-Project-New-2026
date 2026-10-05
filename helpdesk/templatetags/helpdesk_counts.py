"""
Template tags for sidebar badges and counters.

helpdesk_counts.py
"""
from django import template
from django.contrib.auth.models import AnonymousUser

from helpdesk.models import Ticket

register = template.Library()


@register.filter(name='my_ticket_count')
def my_ticket_count(user):
    """Number of open/reopened tickets assigned to the given user."""
    if not user or isinstance(user, AnonymousUser) or not user.is_authenticated:
        return 0
    try:
        return Ticket.objects.filter(
            assigned_to=user,
            status__in=[Ticket.OPEN_STATUS, Ticket.REOPENED_STATUS],
        ).count()
    except Exception:
        return 0
