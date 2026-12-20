import zoneinfo

from django.utils import timezone


class OrganizationTimeZoneMiddleware:
    """Times are entered and shown in the organization's time zone (Settings)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from tasks.models import Organization
        try:
            timezone.activate(zoneinfo.ZoneInfo(Organization.get().time_zone))
        except Exception:  # an unknown zone name falls back to settings.TIME_ZONE
            timezone.deactivate()
        return self.get_response(request)


class ApiCallLogMiddleware:
    """Records requests made with an API key, a personal token or a pager's key, for
    Connected apps › Recent calls. Browser sessions aren't logged."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        caller = getattr(request, 'api_caller', None)
        if caller:
            from .models import ApiCall
            try:
                ApiCall.objects.create(method=request.method[:8], path=request.path[:200], status=response.status_code, caller=caller[:120])
            except Exception:  # never fail a request over its log line
                pass
        return response
