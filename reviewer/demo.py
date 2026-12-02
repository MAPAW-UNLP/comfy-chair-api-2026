import os
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from article.models import Article, ArticleHistory
from chair.models import ReviewAssignment
from conference.models import Conference
from notification.models import Notification
from reviewer.integrations import BIDDING_FIELDS, REVIEW_FIELDS, bidding_window, review_window
from reviewer.models import Bid, Review, ReviewerInvitation, ReviewVersion
from user.models import User

PREFIX = "[DEMO] "
PERIODS = {"bidding": BIDDING_FIELDS, "review": REVIEW_FIELDS}
PRESETS = {"upcoming": (1, 8), "open": (-1, 7), "closed": (-8, -1)}

CHAIR_EMAIL = "chair@demo.com"
NOTIFICATION_TITLES = ["Bidding realizado", "Bidding actualizado", "Revisión asignada", "Revisión designada"]
INVITATIONS = [
    {"conference": "CACIC 2026", "status": "pending", "expires": 5},
    {"conference": "JAIIO 2026", "status": "pending"},
    {"conference": "CONAIISI 2026", "status": "pending", "expires": 2},
    {"conference": "WICC 2026", "status": "accepted", "responded": -3},
    {
        "conference": "CLEI 2026",
        "status": "rejected",
        "responded": -2,
        "reason": "Conflicto de fechas con dictado de materias.",
    },
    {"conference": "SADIO 2025 (Vencida)", "status": "pending", "expires": -1},
]
BIDS = {
    "Mutation Testing en sistemas distribuidos": "Interesado",
    "Cobertura vs Confiabilidad en tests unitarios": "Quizás",
    "Adopción de Scrum en equipos remotos": "No Interesado",
}
ASSIGNMENTS = {
    "Microservicios orientados a eventos en Go": False,
    "Estrategias de escalabilidad en bases de datos NoSQL": False,
    "Compiladores Just-In-Time para WebAssembly": True,
    "Modelos de difusión aplicados a imágenes satelitales": False,
    "Transformers compactos en dispositivos Edge": True,
    "Análisis de ataques de canal lateral en microprocesadores": False,
    "Artículo propio del Revisor para prueba de conflicto": False,
}
PUBLISHED_REVIEW = {
    "score": 3,
    "opinion": "Excelente trabajo formal y experimental. Recomiendo aceptar sin reservas.",
    "chair_comments": "[CONFIDENCIAL-CHAIR] Candidato fuerte a mejor artículo de la sesión de compiladores.",
}
REVIEWS = [
    {
        "article": "Estrategias de escalabilidad en bases de datos NoSQL",
        "published": None,
        "content": {
            "score": 1,
            "opinion": "El artículo presenta buenas ideas sobre sharding, pero las pruebas de estrés están incompletas.",
            "chair_comments": "[CONFIDENCIAL-CHAIR] La metodología es aceptable pero sugiero solicitar mayores "
            "experimentos en la cámara de pruebas.",
        },
        "versions": [],
    },
    {
        "article": "Compiladores Just-In-Time para WebAssembly",
        "published": -2,
        "content": PUBLISHED_REVIEW,
        "versions": [
            {
                "score": 2,
                "opinion": "Buen trabajo con algunas observaciones menores.",
                "chair_comments": "[CONFIDENCIAL-CHAIR] Primera versión con dudas sobre benchmarks.",
            },
            PUBLISHED_REVIEW,
        ],
    },
    {
        "article": "Transformers compactos en dispositivos Edge",
        "published": -1,
        "content": {
            "score": 2,
            "opinion": "Aceptable para su presentación corta.",
            "chair_comments": "[CONFIDENCIAL-CHAIR] Cumple los requisitos.",
        },
        "versions": [],
    },
]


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


def days_from(now, days):
    return None if days is None else now + timedelta(days=days)


@transaction.atomic
def reset_reviewer(uid, conferences, articles):
    now = timezone.now()
    in_demo = {"article__session__conference__title__startswith": PREFIX}

    for model in (Bid, Review, ReviewAssignment):
        model.objects.filter(reviewer_id=uid, **in_demo).delete()
    ReviewerInvitation.objects.filter(reviewer_id=uid, conference__title__startswith=PREFIX).delete()
    Notification.objects.filter(user_id=uid, title__in=NOTIFICATION_TITLES, **in_demo).delete()
    ArticleHistory.objects.filter(created_by_id=uid, event_type="review_received", **in_demo).delete()

    chair = User.objects.filter(email=CHAIR_EMAIL).first()
    for item in INVITATIONS:
        ReviewerInvitation.objects.create(
            reviewer_id=uid,
            conference=conferences[PREFIX + item["conference"]],
            invited_by=chair,
            status=item["status"],
            expires_at=days_from(now, item.get("expires")),
            responded_at=days_from(now, item.get("responded")),
            rejection_reason=item.get("reason", ""),
        )
    for title, choice in BIDS.items():
        Bid.objects.create(reviewer_id=uid, article=articles[PREFIX + title], choice=choice)
    for title, reviewed in ASSIGNMENTS.items():
        ReviewAssignment.objects.create(reviewer_id=uid, article=articles[PREFIX + title], reviewed=reviewed)
    for item in REVIEWS:
        review = Review.objects.create(
            reviewer_id=uid,
            article=articles[PREFIX + item["article"]],
            is_published=item["published"] is not None,
            created_at=days_from(now, item["published"]),
            **item["content"],
        )
        for number, version in enumerate(item["versions"], start=1):
            ReviewVersion.objects.create(review=review, version_number=number, **version)

    demo_conferences().update(**preset_dates("bidding", "open"), **preset_dates("review", "open"))


class DemoResetView(APIView):
    def post(self, request):
        error = denied(request)
        if error:
            return error
        conferences = {c.title: c for c in demo_conferences()}
        articles = {
            a.title: a for a in Article.objects.filter(session__conference__title__startswith=PREFIX)
        }
        needed_conferences = {PREFIX + item["conference"] for item in INVITATIONS}
        needed_articles = {PREFIX + title for title in (*BIDS, *ASSIGNMENTS)}
        if not (needed_conferences <= conferences.keys() and needed_articles <= articles.keys()):
            return Response(
                {"error": "Faltan datos de demo. Corré seed_demo.py en el backend."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reset_reviewer(request.user_id, conferences, articles)
        return Response(periods_payload())
