import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


class SsoIdentity(models.Model):
    """Links a local user to an account at an external identity provider (e.g. Authentik).

    Users are matched on the provider's stable `sub` claim rather than on username or
    email, so renaming someone in the identity provider doesn't orphan their account.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='sso_identities')
    provider = models.CharField(max_length=50)
    subject = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = 'SSO identities'
        constraints = [
            models.UniqueConstraint(fields=['provider', 'subject'], name='unique_sso_identity'),
        ]

    def __str__(self):
        return f'{self.user} @ {self.provider}'


def _hash(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


class Profile(models.Model):
    """What a person may do across the organization. Admins are Django staff; planners
    are marked here; everyone else is a member, who only sees lists shared with them."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profile')
    planner = models.BooleanField(default=False)

    ROLES = [('admin', 'Admin'), ('planner', 'Planner'), ('member', 'Member')]

    @staticmethod
    def role_of(user):
        if user.is_staff or user.is_superuser:
            return 'admin'
        profile = getattr(user, 'profile', None)
        return 'planner' if profile and profile.planner else 'member'

    @classmethod
    def set_role(cls, user, role):
        user.is_staff = role == 'admin'
        user.save(update_fields=['is_staff'])
        cls.objects.update_or_create(user=user, defaults={'planner': role == 'planner'})


# What a connected app may do, as switches on the Connected apps page. Keys start with
# everything on; anything not listed here is always allowed (reading and editing tasks).
APP_PERMISSIONS = [
    ('create', 'Create projects and lists'),
    ('people', 'Add and remove people'),
    ('archive', 'Archive projects when events end'),
    ('reset', 'Reset lists on a schedule'),
]


class ApiKeyQuerySet(models.QuerySet):
    def by_secret(self, secret):
        return self.select_related('user').filter(key_hash=_hash(secret)).first()


class ApiKey(models.Model):
    """A long-lived API key issued to an app that connected through /connect/.

    Unlike the personal DRF token (one per user, shown on the account page), a user can
    have one key per connected app, and revoking one doesn't break the others. Only a
    hash is stored; the key itself is shown to the app once, when it's issued.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='api_keys')
    name = models.CharField(max_length=200, help_text='The app it was issued to, e.g. "Town Hall (hall.example.org)"')
    key_hash = models.CharField(max_length=64, unique=True, editable=False)
    prefix = models.CharField(max_length=8, editable=False, help_text='First characters, to tell keys apart')
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    # Permissions switched off for this key (see APP_PERMISSIONS).
    denied = models.JSONField(default=list, blank=True)

    objects = ApiKeyQuerySet.as_manager()

    class Meta:
        verbose_name = 'API key'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.prefix}…)'

    @classmethod
    def issue(cls, user, name):
        """Create a key and return (api_key, secret). The secret can't be recovered later."""
        secret = 'bt_live_' + secrets.token_urlsafe(32)
        return cls.objects.create(user=user, name=name, key_hash=_hash(secret), prefix=secret[-4:]), secret

    @property
    def app_name(self):
        """"Town Hall (hall.example.org)" → "Town Hall"."""
        return self.name.split(' (')[0]

    @property
    def host(self):
        return self.name.split(' (')[1].rstrip(')') if ' (' in self.name else ''

    @property
    def masked(self):
        return f'bt_live_••••{self.prefix[-4:]}'

    def allows(self, permission):
        return permission not in self.denied

    @property
    def scope_text(self):
        can = ['Projects, lists'] if self.allows('create') else ['Tasks']
        if self.allows('people'):
            can.append('people')
        return ', '.join(can)


class ApiCall(models.Model):
    """One request made with an API key or by a pager (Connected apps › Recent calls)."""

    method = models.CharField(max_length=8)
    path = models.CharField(max_length=200)
    status = models.PositiveSmallIntegerField()
    caller = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']


class ConnectGrant(models.Model):
    """A one-time code handed to an app at the end of /connect/authorize/.

    The app trades it (with the same redirect URI) for an ApiKey at /connect/token/.
    Codes expire after GRANT_LIFETIME and work once.
    """

    GRANT_LIFETIME = timedelta(minutes=5)

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    client_name = models.CharField(max_length=200)
    redirect_uri = models.URLField(max_length=1000)
    code_hash = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def issue(cls, user, client_name, redirect_uri):
        code = secrets.token_urlsafe(32)
        cls.objects.create(user=user, client_name=client_name, redirect_uri=redirect_uri, code_hash=_hash(code))
        return code

    @classmethod
    def redeem(cls, code, redirect_uri):
        """Consume a code. Returns the grant, or None if it's unknown, expired or for another redirect URI."""
        cls.objects.filter(created_at__lt=timezone.now() - cls.GRANT_LIFETIME).delete()
        grant = cls.objects.select_related('user').filter(code_hash=_hash(code)).first()
        if grant is None:
            return None
        grant.delete()  # single use, even when the redirect URI is wrong
        if grant.redirect_uri != redirect_uri or not grant.user.is_active:
            return None
        return grant


class LoginLink(models.Model):
    """A one-time sign-in link a connected app (with a staff key) hands to one of its users,
    so people whose accounts the app created can open Belltower without a password.

    Links last LIFETIME and work once. They're never issued for staff or superusers.
    """

    LIFETIME = timedelta(minutes=2)

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    next_url = models.CharField(max_length=500, default='/')
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def issue(cls, user, next_url='/'):
        token = secrets.token_urlsafe(32)
        cls.objects.create(user=user, token_hash=_hash(token), next_url=next_url)
        return token

    @classmethod
    def redeem(cls, token):
        """Consume a link. Returns it, or None if it's unknown, expired or its user can't use it."""
        cls.objects.filter(created_at__lt=timezone.now() - cls.LIFETIME).delete()
        link = cls.objects.select_related('user').filter(token_hash=_hash(token)).first()
        if link is None:
            return None
        link.delete()
        user = link.user
        if not user.is_active or user.is_staff or user.is_superuser:
            return None
        return link
