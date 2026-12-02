import os
from datetime import timedelta

from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from chair.models import ReviewAssignment
from conference.models import Conference
from reviewer.integrations import BIDDING_FIELDS, REVIEW_FIELDS, bidding_window, review_window
from reviewer.models import ReviewerInvitation

PREFIX = "[DEMO] "
PERIODS = {"bidding": BIDDING_FIELDS, "review": REVIEW_FIELDS}
PRESETS = {"upcoming": (1, 8), "open": (-1, 7), "closed": (-8, -1)}


def demo_conferences():
    return Conference.objects.filter(title__startswith=PREFIX).order_by("id")


def preset_dates(period, state):
    today = timezone.now().date()
    return {
        field: today + timedelta(days=days)
        for field, days in zip(PERIODS[period], PRESETS[state])
    }


def denied(request):
    if os.environ.get("DEMO_MODE") != "1":
        return Response({"error": "El modo demo está apagado"}, status=status.HTTP_404_NOT_FOUND)
    uid = getattr(request, "user_id", None)
    is_demo_reviewer = (
        ReviewerInvitation.objects.filter(reviewer_id=uid, conference__title__startswith=PREFIX).exists()
        or ReviewAssignment.objects.filter(
            reviewer_id=uid, deleted=False, article__session__conference__title__startswith=PREFIX
        ).exists()
    )
    if not is_demo_reviewer:
        return Response(
            {"error": "No sos revisor de las conferencias de demo"}, status=status.HTTP_403_FORBIDDEN
        )
    return None


def periods_payload():
    conference = demo_conferences().first()
    now = timezone.now()
    payload = {}
    for period, window in (("bidding", bidding_window(conference)), ("review", review_window(conference))):
        start, end = (getattr(conference, field) for field in PERIODS[period])
        if window.is_open(now):
            state = "open"
        else:
            state = "upcoming" if window.start and now < window.start else "closed"
        payload[period] = {"start": start, "end": end, "state": state}
    return payload


class DemoPeriodsSerializer(serializers.ModelSerializer):
    period = serializers.ChoiceField(choices=list(PERIODS), required=False)
    state = serializers.ChoiceField(choices=list(PRESETS), required=False)

    class Meta:
        model = Conference
        fields = ["period", "state", *BIDDING_FIELDS, *REVIEW_FIELDS]

    def validate(self, data):
        period, state = data.pop("period", None), data.pop("state", None)
        if (period is None) != (state is None):
            raise serializers.ValidationError("period y state se envían juntos")
        if period:
            data.update(preset_dates(period, state))
        for start_field, end_field in PERIODS.values():
            start = data.get(start_field, getattr(self.instance, start_field))
            end = data.get(end_field, getattr(self.instance, end_field))
            if start and end and end < start:
                raise serializers.ValidationError("La fecha de cierre no puede ser anterior a la de inicio")
        return data


class DemoPeriodsView(APIView):
    def get(self, request):
        error = denied(request)
        if error:
            return error
        return Response(periods_payload())

    def patch(self, request):
        error = denied(request)
        if error:
            return error
        serializer = DemoPeriodsSerializer(demo_conferences().first(), data=request.data, partial=True)
        if not serializer.is_valid():
            message = serializer.errors.get("non_field_errors", ["Fechas o estado inválidos"])[0]
            return Response({"error": message}, status=status.HTTP_400_BAD_REQUEST)
        if serializer.validated_data:
            demo_conferences().update(**serializer.validated_data)
        return Response(periods_payload())
