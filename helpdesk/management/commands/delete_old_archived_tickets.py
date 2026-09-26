from django.core.management.base import BaseCommand
from django.utils import timezone
from helpdesk.models import Ticket
from datetime import timedelta

class Command(BaseCommand):
    help = 'Delete tickets that have been archived for more than 10 days.'

    def handle(self, *args, **kwargs):
        ten_days_ago = timezone.now() - timedelta(days=30)
        deleted_count, _ = Ticket.objects.filter(is_archived=True, archived_date__lt=ten_days_ago).delete()
        self.stdout.write(self.style.SUCCESS(f'Successfully deleted {deleted_count} archived tickets.'))
