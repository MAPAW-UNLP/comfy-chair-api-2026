import os
from datetime import timedelta
from unittest import mock

from django.urls import reverse
from django.utils import timezone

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
