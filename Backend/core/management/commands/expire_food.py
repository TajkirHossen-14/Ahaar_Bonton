from django.core.management.base import BaseCommand
from django.utils.translation import gettext_lazy as _, ngettext

from food.services.matching import FoodMatcher


class Command(BaseCommand):
    help = _("Mark expired food posts and decrease donor trust scores")

    def handle(self, *args, **kwargs):
        count = FoodMatcher().auto_expire_old_posts()
        if count > 0:
            message = ngettext("Expired %(count)d post.", "Expired %(count)d posts.", count) % {"count": count}
            self.stdout.write(self.style.SUCCESS(message))
        else:
            self.stdout.write(self.style.WARNING(_("No posts to expire.")))
