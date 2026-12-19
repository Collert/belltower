import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from tasks.cleanup import run_cleanup


class Command(BaseCommand):
    help = 'Periodically archive finished projects and lists, reset daily checklists and tidy up.'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true', help='Run the cleanup once and exit (for cron).')
        parser.add_argument(
            '--interval', type=int, default=settings.BELLTOWER['CLEANUP_INTERVAL_SECONDS'],
            help='Seconds between runs (default: BELLTOWER_CLEANUP_INTERVAL_SECONDS).',
        )

    def handle(self, *args, once, interval, **options):
        while True:
            close_old_connections()
            done = run_cleanup()
            if any(done.values()) or once:
                self.stdout.write(
                    'Housekeeping: {archived_projects} projects and {archived_lists} lists archived, '
                    '{reset_projects} daily projects reset, {deleted_projects} archived projects deleted.'.format(**done)
                )
            if once:
                return
            time.sleep(interval)
