from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class EmailOrUsernameBackend(ModelBackend):
    """Sign in with a username or, when exactly one account uses it, an email address."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        user = super().authenticate(request, username=username, password=password, **kwargs)
        if user is not None or not username or '@' not in username:
            return user
        matches = list(get_user_model().objects.filter(email__iexact=username)[:2])
        if len(matches) != 1:
            return None
        user = matches[0]
        return user if user.check_password(password) and self.user_can_authenticate(user) else None
