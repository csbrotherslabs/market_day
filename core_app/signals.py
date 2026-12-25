from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import Profile


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, update_fields=None, **kwargs):
    if created:
        Profile.objects.create(user=instance)
        from core_app.grants import create_buyer_grant
        create_buyer_grant(instance)
    elif update_fields and "last_login" in update_fields:
        # Keep the login actor's role available without writing a cached (possibly stale) profile.
        getattr(instance, "profile", None)



from django.contrib.auth.signals import user_logged_in


@receiver(user_logged_in)
def stamp_auth_generation(sender, request, user, **kwargs):
    from core_app.auth_security import SESSION_KEY
    generation = Profile.objects.filter(user=user).values_list("session_generation", flat=True).first()
    if request is not None and generation is not None:
        request.session[SESSION_KEY] = generation

# Withdraw only the signed-out browser's foreground sharing session.
from django.contrib.auth.signals import user_logged_out

@receiver(user_logged_out)
def md7_tracking_logout(sender, request, user, **kwargs):
    if request is not None and user is not None:
        from core_app.delivery_tracking import revoke_browser
        revoke_browser(user, request.session.session_key)
