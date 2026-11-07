from django.core.management.base import BaseCommand
from core.reporting import run_due_jobs

class Command(BaseCommand):
    help='Generate due half-month/monthly reports and database/media backups.'
    def handle(self,*args,**kwargs): run_due_jobs();self.stdout.write('Scheduled jobs checked.')
