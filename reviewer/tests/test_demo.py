import os
from datetime import timedelta
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from article.models import ArticleHistory
from chair.models import ReviewAssignment
from notification.models import Notification
from reviewer.demo import ASSIGNMENTS, BIDS, INVITATIONS, PREFIX
from reviewer.models import Bid, Review, ReviewerInvitation, ReviewVersion

from .base import ReviewerTestCase


class DemoTestCase(ReviewerTestCase):
    def setUp(self):
        super().setUp()
        entorno = mock.patch.dict(os.environ, {"DEMO_MODE": "1"})
        entorno.start()
        self.addCleanup(entorno.stop)
        self.hoy = timezone.now().date()
        self.demo = self.crear_conferencia(title="[DEMO] Conferencia A")
        self.otra_demo = self.crear_conferencia(title="[DEMO] Conferencia B")
        self.real = self.crear_conferencia()
        self.sesion = self.crear_sesion(self.demo)
        self.revisor = self.crear_usuario()
        self.articulo = self.crear_articulo(sesion=self.sesion)
        self.crear_asignacion(self.revisor, self.articulo)
        self.cliente = self.cliente_de(self.revisor)


class PeriodosDemoTests(DemoTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("reviewer-demo-periods")

    def patch(self, datos):
        return self.cliente.patch(self.url, datos, format="json")

    def ventana(self, periodo):
        respuesta = self.cliente.get(reverse("reviewer-session-periods", args=[self.sesion.id]))
        return respuesta.json()[periodo]

    def test_sin_token_401(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_modo_demo_apagado_404(self):
        with mock.patch.dict(os.environ, {"DEMO_MODE": ""}):
            self.assertEqual(self.cliente.get(self.url).status_code, 404)
            self.assertEqual(self.patch({"period": "bidding", "state": "closed"}).status_code, 404)
        self.demo.refresh_from_db()
        self.assertIsNone(self.demo.bidding_end)

    def test_no_revisor_de_demo_403(self):
        revisor_real = self.crear_usuario()
        self.crear_asignacion(revisor_real, self.crear_articulo(sesion=self.crear_sesion(self.real)))
        respuesta = self.cliente_de(revisor_real).patch(
            self.url, {"period": "bidding", "state": "closed"}, format="json"
        )
        self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(respuesta.json(), {"error": "No sos revisor de las conferencias de demo"})

    def test_asignacion_borrada_no_habilita(self):
        usuario = self.crear_usuario()
        self.crear_asignacion(usuario, self.articulo, deleted=True)
        self.assertEqual(self.cliente_de(usuario).get(self.url).status_code, 403)

    def test_get_sin_fechas_esta_abierto(self):
        self.assertEqual(
            self.cliente.get(self.url).json(),
            {
                "bidding": {"start": None, "end": None, "state": "open"},
                "review": {"start": None, "end": None, "state": "open"},
            },
        )

    def test_estados_rapidos_mueven_la_ventana_real(self):
        for periodo in ("bidding", "review"):
            for estado, abierta in (("upcoming", False), ("open", True), ("closed", False)):
                with self.subTest(periodo=periodo, estado=estado):
                    respuesta = self.patch({"period": periodo, "state": estado})
                    self.assertEqual(respuesta.status_code, 200)
                    self.assertEqual(respuesta.json()[periodo]["state"], estado)
                    self.assertEqual(self.ventana(periodo)["is_open"], abierta)

    def test_estado_rapido_no_toca_el_otro_periodo(self):
        self.patch({"period": "bidding", "state": "closed"})
        self.demo.refresh_from_db()
        self.assertIsNone(self.demo.review_start)
        self.assertIsNone(self.demo.review_end)

    def test_solo_cambia_conferencias_de_demo(self):
        self.patch({"period": "bidding", "state": "open"})
        for conferencia in (self.demo, self.otra_demo, self.real):
            conferencia.refresh_from_db()
        self.assertEqual(self.demo.bidding_end, self.hoy + timedelta(days=7))
        self.assertEqual(self.otra_demo.bidding_end, self.hoy + timedelta(days=7))
        self.assertIsNone(self.real.bidding_end)

    def test_fechas_exactas_y_null(self):
        respuesta = self.patch({"bidding_start": "2026-12-02", "bidding_end": "2026-12-10"})
        self.assertEqual(respuesta.json()["bidding"]["start"], "2026-12-02")
        self.assertEqual(respuesta.json()["bidding"]["end"], "2026-12-10")
        respuesta = self.patch({"bidding_start": None, "bidding_end": None})
        self.assertEqual(respuesta.json()["bidding"], {"start": None, "end": None, "state": "open"})

    def test_cierre_anterior_al_inicio_400(self):
        respuesta = self.patch({"review_start": "2026-12-10", "review_end": "2026-12-02"})
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(
            respuesta.json(), {"error": "La fecha de cierre no puede ser anterior a la de inicio"}
        )

    def test_datos_invalidos_400(self):
        for datos in ({"bidding_start": "ayer"}, {"period": "bidding", "state": "x"}, {"state": "open"}, []):
            with self.subTest(datos=datos):
                respuesta = self.patch(datos)
                self.assertEqual(respuesta.status_code, 400)
                self.assertIn("error", respuesta.json())

    def test_no_cambia_otros_campos_de_la_conferencia(self):
        self.patch({"title": "Otro título", "period": "bidding", "state": "open"})
        self.demo.refresh_from_db()
        self.assertEqual(self.demo.title, "[DEMO] Conferencia A")


class ReinicioDemoTests(DemoTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("reviewer-demo-reset")
        self.autor = self.crear_usuario()
        for item in INVITATIONS:
            self.crear_conferencia(title=PREFIX + item["conference"])
        self.articulos = {
            titulo: self.crear_articulo(autor=self.autor, sesion=self.sesion, title=PREFIX + titulo)
            for titulo in (*BIDS, *ASSIGNMENTS)
        }

    def reiniciar(self):
        respuesta = self.cliente.post(self.url)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def estado(self):
        return {
            "invitaciones": sorted(
                ReviewerInvitation.objects.filter(reviewer=self.revisor).values_list(
                    "conference__title", "status", "rejection_reason"
                )
            ),
            "bids": sorted(Bid.objects.filter(reviewer=self.revisor).values_list("article__title", "choice")),
            "asignaciones": sorted(
                ReviewAssignment.objects.filter(reviewer=self.revisor).values_list(
                    "article__title", "reviewed", "deleted"
                )
            ),
            "reviews": sorted(
                Review.objects.filter(reviewer=self.revisor).values_list(
                    "article__title", "score", "opinion", "chair_comments", "is_published"
                )
            ),
            "versiones": sorted(
                ReviewVersion.objects.filter(review__reviewer=self.revisor).values_list(
                    "version_number", "score"
                )
            ),
            "notificaciones": sorted(
                Notification.objects.filter(user=self.revisor).values_list("title", "read")
            ),
        }

    def test_sin_token_401(self):
        self.assertEqual(self.client.post(self.url).status_code, 401)

    def test_modo_demo_apagado_404_y_no_borra(self):
        with mock.patch.dict(os.environ, {"DEMO_MODE": ""}):
            self.assertEqual(self.cliente.post(self.url).status_code, 404)
        self.assertTrue(ReviewAssignment.objects.filter(reviewer=self.revisor, article=self.articulo).exists())

    def test_no_revisor_de_demo_403(self):
        self.assertEqual(self.cliente_de(self.crear_usuario()).post(self.url).status_code, 403)

    def test_faltan_datos_de_demo_400_y_no_borra(self):
        self.articulos["Microservicios orientados a eventos en Go"].delete()
        respuesta = self.cliente.post(self.url)
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(
            respuesta.json(), {"error": "Faltan datos de demo. Corré seed_demo.py en el backend."}
        )
        self.assertTrue(ReviewAssignment.objects.filter(reviewer=self.revisor, article=self.articulo).exists())

    def test_deja_el_estado_del_seed(self):
        self.reiniciar()
        estado = self.estado()
        self.assertEqual(
            [fila[1] for fila in estado["invitaciones"]],
            [i["status"] for i in sorted(INVITATIONS, key=lambda i: PREFIX + i["conference"])],
        )
        self.assertEqual(estado["bids"], sorted((PREFIX + t, c) for t, c in BIDS.items()))
        self.assertEqual(
            estado["asignaciones"], sorted((PREFIX + t, r, False) for t, r in ASSIGNMENTS.items())
        )
        self.assertEqual(sorted(fila[-1] for fila in estado["reviews"]), [False, True, True])
        self.assertEqual(estado["versiones"], [(1, 2), (2, 3)])
        self.assertEqual(
            len(estado["notificaciones"]), len(INVITATIONS) + len(BIDS) + len(ASSIGNMENTS)
        )

    def test_renueva_los_vencimientos(self):
        self.reiniciar()
        ReviewerInvitation.objects.filter(reviewer=self.revisor).update(
            expires_at=timezone.now() - timedelta(days=30)
        )
        self.reiniciar()
        vigente = ReviewerInvitation.objects.get(reviewer=self.revisor, conference__title="[DEMO] CACIC 2026")
        vencida = ReviewerInvitation.objects.get(
            reviewer=self.revisor, conference__title="[DEMO] SADIO 2025 (Vencida)"
        )
        self.assertFalse(vigente.is_expired())
        self.assertTrue(vencida.is_expired())

    def test_deshace_el_recorrido_del_tester_y_es_repetible(self):
        self.reiniciar()
        inicial = self.estado()
        articulo = self.articulos["Estrategias de escalabilidad en bases de datos NoSQL"]
        invitacion = ReviewerInvitation.objects.get(
            reviewer=self.revisor, conference__title="[DEMO] CACIC 2026"
        )
        review = Review.objects.get(reviewer=self.revisor, article=articulo)
        for respuesta in (
            self.cliente.post(reverse("reviewer-invitation-accept", args=[invitacion.id])),
            self.cliente.post("/api/bidding/", {"article": articulo.id, "choice": "Interesado"}, format="json"),
            self.cliente.put(reverse("review-publish", args=[review.id])),
        ):
            self.assertLess(respuesta.status_code, 300, respuesta.content)
        Notification.objects.filter(user=self.revisor).update(read=True)
        self.assertNotEqual(self.estado(), inicial)

        self.reiniciar()

        self.assertEqual(self.estado(), inicial)
        self.assertFalse(ArticleHistory.objects.filter(event_type="review_received").exists())

    def test_no_toca_a_otros_ni_lo_que_no_es_demo(self):
        otro = self.crear_usuario()
        articulo_real = self.crear_articulo(sesion=self.crear_sesion(self.real))
        articulo_demo = self.articulos["Compiladores Just-In-Time para WebAssembly"]
        self.crear_asignacion(self.revisor, articulo_real)
        review_real = self.crear_review(self.revisor, articulo_real)
        self.crear_asignacion(otro, articulo_demo)
        review_de_otro = self.crear_review(otro, articulo_demo, publicada=True)
        bid_de_otro = Bid.objects.create(reviewer=otro, article=articulo_demo, choice="Quizás")
        avisos_de_otro = Notification.objects.filter(user=otro).count()

        self.reiniciar()

        self.assertTrue(ReviewAssignment.objects.filter(reviewer=self.revisor, article=articulo_real).exists())
        self.assertTrue(Review.objects.filter(id=review_real.id).exists())
        self.assertTrue(Review.objects.filter(id=review_de_otro.id).exists())
        self.assertTrue(Bid.objects.filter(id=bid_de_otro.id).exists())
        self.assertEqual(Notification.objects.filter(user=otro).count(), avisos_de_otro)
        self.real.refresh_from_db()
        self.assertIsNone(self.real.bidding_end)

    def test_deja_abiertos_los_dos_periodos(self):
        self.cliente.patch(
            reverse("reviewer-demo-periods"), {"period": "bidding", "state": "closed"}, format="json"
        )
        datos = self.reiniciar().json()
        self.assertEqual(datos["bidding"]["state"], "open")
        self.assertEqual(datos["review"]["state"], "open")
        self.assertEqual(datos["bidding"]["end"], (self.hoy + timedelta(days=7)).isoformat())

    def test_la_respuesta_no_expone_comentarios_confidenciales(self):
        respuesta = self.reiniciar()
        self.assertTrue(Review.objects.filter(chair_comments__contains="CONFIDENCIAL-CHAIR").exists())
        self.assertNotIn(b"CONFIDENCIAL-CHAIR", respuesta.content)
        self.assertNotIn(b"chair_comments", respuesta.content)
