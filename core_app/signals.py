from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import Profile


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, update_fields=None, **kwargs):
    if created:
        Profile.objects.create(user=instance)
    elif update_fields and "last_login" in update_fields:
        # Keep the login actor's role available without writing a cached (possibly stale) profile.
        getattr(instance, "profile", None)

