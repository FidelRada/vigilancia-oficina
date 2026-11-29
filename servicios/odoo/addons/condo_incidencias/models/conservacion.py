"""T3.8 y T3.9: conservacion 3/90/30 y factor de escala del reloj.

La edad se evalua EN EL CRON (ahora - fecha_alta contra plazo / factor), no con una fecha de purga fija: asi un factor distinto de 1 solo
cambia cuanto hay que esperar y el resultado logico es el mismo. El factor NUNCA toca el reloj del anfitrion ni `datetime.now()`.
Solo codigo del servidor (env.su): el prefijo `_` impide llamarlo por RPC o JSON-2 y el contexto del cliente no lo dispara."""
import logging
import math
import re
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError

from .incidencia import ABIERTAS, ctx_limpio

_logger = logging.getLogger(__name__)
ESCALA_MIN, ESCALA_MAX = 1.0, 10000.0
LOTE_ACCESOS = 500
# Un plazo en dias debe estar entre 1 minuto y 10 anos: fuera de ese rango (1e308, 800000, 1e-9...) desborda timedelta o borraria todo de
# inmediato, asi que se ignora y vale el defecto (D-B1).
DIAS_MIN, DIAS_MAX = 1.0 / 1440.0, 3650.0
# Solo decimales ASCII (I1): sin signo, sin exponente, sin guion bajo, sin digitos de otros alfabetos ni saltos de linea.
NUM_ESTRICTO = re.compile(r"[0-9]{1,12}(\.[0-9]{1,12})?")


def _decimal_estricto(crudo):
    """Convierte el valor de un parametro a float SOLO si es un decimal ASCII (se tolera espacio al inicio y al final, no otros blancos)."""
    t = str(crudo).strip(" ")
    return float(t) if NUM_ESTRICTO.fullmatch(t) else None


def _exige_servidor(env):
    # env.su: solo codigo del servidor (cron, shell). Un contexto del cliente no lo activa (igual que en la Fase 2).
    if not env.su:
        raise AccessError("La conservacion solo la ejecuta el servidor (cron).")


class CondoIncidenciaConservacion(models.Model):
    _inherit = "condo.incidencia"

    # ---------- T3.9: factor de escala ----------
    @api.model
    def _escala(self):
        """Factor de aceleracion de los plazos (condo.escala_tiempo). 1 = reloj real. Debe ser finito y estar entre 1 y 10000; un valor
        invalido (0, negativo, inf, nan, texto, vacio) se ignora con aviso y vale 1. Solo escala umbrales; no cambia ningun reloj."""
        crudo = self.env["ir.config_parameter"].sudo().get_param("condo.escala_tiempo", "1")
        v = _decimal_estricto(crudo)
        if v is None or not math.isfinite(v) or v < ESCALA_MIN or v > ESCALA_MAX:
            _logger.warning("condo: condo.escala_tiempo=%.40r invalido (se exige un decimal ASCII entre 1 y 10000); se usa 1", crudo)
            return 1.0
        if v != 1.0:
            _logger.warning("condo: ATENCION, condo.escala_tiempo=%s: los plazos corren %sx mas rapido (solo para pruebas)", v, v)
        return v

    @api.model
    def _dias_conservacion(self, clave, defecto):
        """Plazo en dias de un parametro: decimal ASCII entre 1 minuto y 3650 dias; si no se usa el defecto (un 0 borraria todo de
        inmediato y un valor enorme desborda timedelta y tumbaba el cron: D-B1)."""
        crudo = self.env["ir.config_parameter"].sudo().get_param(clave, defecto)
        v = _decimal_estricto(crudo)
        if v is None or not math.isfinite(v) or v < DIAS_MIN or v > DIAS_MAX:
            _logger.warning("condo: %s=%.40r invalido (decimal entre 1 minuto y 3650 dias); se usa el defecto %s dias", clave, crudo, defecto)
            return float(defecto)
        return v

    # ---------- T3.8: conservacion ----------
    @api.model
    def _cron_conservacion(self):
        """Foto de incidencia ABIERTA (sin confirmar) a los 3 dias -> borra y orden 'plazo'; foto y clip de incidencia CONFIRMADA a los 90
        dias -> borra y orden 'vencida'; registro de accesos a los 30 dias. Idempotente; un savepoint por incidencia (un fallo no aborta el
        lote y se reintenta en el ciclo siguiente). Una incidencia caduca cuando su evidencia MAS ANTIGUA cumple el plazo (la edad cuenta
        desde la primera captura). Los metadatos no se purgan aqui (Q14: _cron_metadatos, apagado por parametro)."""
        _exige_servidor(self.env)
        S = ctx_limpio(self).sudo()
        esc = S._escala()
        ahora = fields.Datetime.now()
        lim_foto = ahora - timedelta(days=S._dias_conservacion("condo.foto_sin_confirmar_dias", 3) / esc)
        lim_infr = ahora - timedelta(days=S._dias_conservacion("condo.infraccion_dias", 90) / esc)
        Ev = S.env["condo.evidencia"]
        n_foto = self._purga_incidencias(S, Ev.search([("incidencia_id.estado", "in", ABIERTAS), ("fecha_alta", "<=", lim_foto)]),
                                         "plazo", "Foto sin confirmar vencida por plazo: eliminada (conservacion).")
        n_infr = self._purga_incidencias(S, Ev.search([("incidencia_id.estado", "=", "confirmada"), ("fecha_alta", "<=", lim_infr)]),
                                         "vencida", "Evidencia de infraccion vencida por plazo: eliminada (conservacion).")
        # D-B3: una incidencia CERRADA sin confirmar (descartada o archivada) no debe conservar evidencia: normalmente ya se borro al cerrarla;
        # si quedo alguna (restauracion de un volcado, fallo a mitad), se purga con el plazo de la foto sin confirmar (3 dias).
        n_cerr = self._purga_incidencias(S, Ev.search([("incidencia_id.estado", "in", ("descartada", "archivada_sin_revisar")),
                                                       ("fecha_alta", "<=", lim_foto)]),
                                         None, "Evidencia de una incidencia cerrada sin confirmar vencida por plazo: eliminada (conservacion).")
        n_acc = S.env["condo.registro_acceso"]._purga_vencidos()
        _logger.info("condo cron conservacion (escala %s): fotos=%d infracciones=%d cerradas=%d accesos=%d", esc, n_foto, n_infr, n_cerr, n_acc)
        return {"fotos": n_foto, "infracciones": n_infr, "cerradas": n_cerr, "accesos": n_acc}

    @api.model
    def _purga_incidencias(self, S, evidencias, motivo, nota):
        n = 0
        for inc in evidencias.mapped("incidencia_id"):
            try:
                with self.env.cr.savepoint():
                    # motivo None = incidencia cerrada: el motivo de la orden sigue al estado (descartada / archivada)
                    inc._borra_evidencia_y_ordena(motivo or ("descartada" if inc.estado == "descartada" else "archivada"))
                    inc.message_post(body=nota, message_type="notification", subtype_xmlid="mail.mt_note")
                n += 1
            except Exception:
                _logger.exception("condo cron conservacion: no se pudo purgar la incidencia %s (%s); se reintenta en el siguiente ciclo",
                                  inc.id, motivo)
        return n


class CondoRegistroAccesoConservacion(models.Model):
    _inherit = "condo.registro_acceso"

    @api.model
    def _purga_vencidos(self):
        """Borra los accesos con mas de `condo.accesos_dias` (30) / factor, por lotes. No toca consentimientos ni imagenes de referencia.
        Reutilizable por la Fase 4 (T4.5). Edad = ahora - fecha_hora del acceso."""
        _exige_servidor(self.env)
        S = ctx_limpio(self).sudo()
        lim = fields.Datetime.now() - timedelta(days=S.env["condo.incidencia"]._dias_conservacion("condo.accesos_dias", 30)
                                                / S.env["condo.incidencia"]._escala())
        total = 0
        while True:
            lote = S.search([("fecha_hora", "<=", lim)], limit=LOTE_ACCESOS)
            if not lote:
                return total
            try:
                with self.env.cr.savepoint():
                    lote.unlink()
            except Exception:
                _logger.exception("condo cron conservacion: no se pudo borrar un lote de accesos; se reintenta en el siguiente ciclo")
                return total
            total += len(lote)
