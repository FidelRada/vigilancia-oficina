import logging
import re
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import html_escape

from .incidencia import ABIERTAS, ctx_limpio

_logger = logging.getLogger(__name__)
# Misma lista blanca que el conector (borrados.py) y el controlador de clips (clip_api.py). Se usa con fullmatch y termina en \Z: con `$`,
# match() aceptaria un salto de linea final (H3 del auditor).
ID_VALIDO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


class CondoOrdenBorrado(models.Model):
    _name = "condo.orden_borrado"
    _description = "Orden de borrado Odoo -> conector -> Frigate (Fase 3)"

    # ondelete=cascade se conserva, pero _cron_metadatos salta las incidencias con ordenes vivas (R8)
    incidencia_id = fields.Many2one("condo.incidencia", required=True, ondelete="cascade", index=True)
    evidencia_ref = fields.Char("Evidencia(s)")
    motivo = fields.Selection([("descartada", "Descartada"), ("vencida", "Vencida"), ("archivada", "Archivada"), ("plazo", "Plazo"),
                               ("confirmada", "Confirmada (copia en Odoo hecha)")],
                              required=True)
    # omitida: otra incidencia no cerrada referencia el mismo frigate_id; el original NO se ordena borrar (H1). fallida sin
    # evidencia_ref: la referencia no cumple la lista blanca (H4); queda visible con `nota` y alerta, y el cron no la reabre.
    estado = fields.Selection([("pendiente", "Pendiente"), ("ejecutada", "Ejecutada"), ("fallida", "Fallida"), ("omitida", "Omitida")],
                              default="pendiente", required=True)
    nota = fields.Char("Motivo de omision o fallo")
    intentos = fields.Integer(default=0)
    rondas = fields.Integer("Rondas de reintento del servidor", default=0)
    alertada = fields.Boolean(default=False)
    fecha_confirmacion = fields.Datetime()

    _orden_unica = models.Constraint("UNIQUE (incidencia_id, motivo)", "Ya existe una orden para esa incidencia y motivo.")

    @api.model
    def listar_pendientes(self):
        self = ctx_limpio(self)
        self.env["condo.incidencia"]._chequea_servicio_estricto()      # R-3: tampoco el Administrador tecnico (no cierra ordenes sin borrar)
        return self.sudo().search([("estado", "=", "pendiente")]).read(["incidencia_id", "evidencia_ref", "motivo", "intentos"])

    @api.model
    def marcar_resultado(self, orden_id, resultado):
        """Solo estado, intentos y fecha de confirmacion (permiso minimo del bot)."""
        self = ctx_limpio(self)
        self.env["condo.incidencia"]._chequea_servicio_estricto()      # R-3: tampoco el Administrador tecnico (no cierra ordenes sin borrar)
        if resultado not in ("ejecutada", "fallida"):
            raise UserError("resultado invalido")
        if isinstance(orden_id, bool) or not isinstance(orden_id, int):
            raise UserError("orden_id debe ser un entero")
        o = self.sudo().browse(orden_id).exists()
        if not o:
            raise UserError("orden inexistente")
        if o.estado != "pendiente":     # sin reabrir ni cambiar un resultado: pendiente -> ejecutada | fallida y nada mas
            raise UserError("la orden ya esta %s: no se cambia" % o.estado)
        o.write({"estado": resultado, "intentos": o.intentos + 1,
                 "fecha_confirmacion": fields.Datetime.now() if resultado == "ejecutada" else False})
        return True

    # ---------- T3.5: creacion idempotente (solo codigo del servidor; el prefijo _ impide llamarlo por RPC/JSON-2) ----------
    @api.model
    def _crea_orden_para(self, incidencia, motivo):
        """Busca o crea la orden (incidencia, motivo). Idempotente: una orden previa (cualquier estado) se devuelve tal cual, sin
        reabrirla ni duplicarla (R7). evidencia_ref = frigate_id de la incidencia, solo si cumple la lista blanca."""
        S = self.sudo()
        previa = S.search([("incidencia_id", "=", incidencia.id), ("motivo", "=", motivo)], limit=1)
        if previa:
            return previa
        inc = incidencia.sudo()
        ref = inc.frigate_id or ""
        vals = {"incidencia_id": incidencia.id, "motivo": motivo, "evidencia_ref": ref}
        if not ID_VALIDO.fullmatch(ref) or ".." in ref:
            # H4: no se cierra como ejecutada algo que no se borro: queda fallida, visible, con motivo y alerta al administrador
            _logger.warning("condo orden: frigate_id de la incidencia %s no cumple la lista blanca; orden fallida sin referencia",
                            incidencia.id)
            vals.update(evidencia_ref=False, estado="fallida", alertada=True,
                        nota="frigate_id fuera de la lista blanca: no se ordeno ningun borrado en el origen")
            sin_ref = True
        else:
            sin_ref = False
            otras = S.env["condo.incidencia"].search([("frigate_id", "=", ref), ("id", "!=", incidencia.id),
                                                      ("estado", "not in", ("descartada", "archivada_sin_revisar"))])
            if motivo == "vencida":
                # D-B2: una confirmada hermana que TAMBIEN esta vencida (su evidencia mas antigua ya cumplio el plazo, o no le queda
                # evidencia) no retiene el original: sin esto dos confirmadas con el mismo frigate_id se omitian una a la otra para siempre.
                # Una confirmada hermana aun dentro de su plazo si lo retiene (necesita el original), igual que una abierta.
                lim = fields.Datetime.now() - timedelta(days=S.env["condo.incidencia"]._dias_conservacion("condo.infraccion_dias", 90)
                                                        / S.env["condo.incidencia"]._escala())
                otras = otras.filtered(lambda o: not (o.estado == "confirmada" and all(e.fecha_alta <= lim for e in o.evidencia_ids)))
            otras = otras[:1]
            if otras:
                # H1: el original de otra incidencia no cerrada (misma deteccion, otra regla) no se borra con esta orden
                vals.update(estado="omitida", nota="el frigate_id lo referencia la incidencia %d, aun no cerrada" % otras.id)
        with self.env.cr.savepoint():
            o = S.create(vals)
        if sin_ref:
            o._alerta_al_administrador(
                "Borrado imposible: referencia invalida (orden %d)" % o.id,
                "La orden %d (incidencia %d, motivo %s) no tiene una referencia valida del original: no se borro nada en el origen. "
                "Requiere intervencion manual." % (o.id, incidencia.id, motivo))
        return o

    # ---------- reintento de ordenes fallidas por el servidor (el bot no puede reabrir una fallida) ----------
    @api.model
    def _cron_reintenta_fallidas(self):
        S = self.sudo()
        tope = int(S._param_rondas())
        reabiertas = alertadas = 0
        for o in S.search([("estado", "=", "fallida"), ("evidencia_ref", "!=", False)]):
            if o.rondas < tope:
                o.write({"estado": "pendiente", "rondas": o.rondas + 1, "fecha_confirmacion": False})
                reabiertas += 1
            elif not o.alertada:
                o.write({"alertada": True})
                o._alerta_al_administrador()
                alertadas += 1
        return {"reabiertas": reabiertas, "alertadas": alertadas}

    @api.model
    def _param_rondas(self):
        try:
            return max(0, int(float(self.env["ir.config_parameter"].sudo().get_param("condo.borrado_rondas_max", "3"))))
        except ValueError:
            return 3

    def _alerta_al_administrador(self, nombre=None, detalle=None):
        for o in self:
            a = self.env["condo.alerta"].sudo().create({
                "name": nombre or "Borrado fallido tras %d rondas (orden %d)" % (o.rondas, o.id),
                "detalle": detalle or "La orden %d (incidencia %d, motivo %s) no pudo borrar el original. Requiere intervencion manual." % (
                    o.id, o.incidencia_id.id, o.motivo)})
            for u in self.env.ref("condo_incidencias.condo_administrador").sudo().user_ids.filtered("active"):
                a.activity_schedule("mail.mail_activity_data_todo", user_id=u.id, summary=a.name, note=html_escape(a.detalle))

    # ---------- T3.13: reaplicacion tras restaurar una copia (solo servidor; NO es metodo del bot) ----------
    # Motivos cuyo borrado cierra la incidencia sin confirmar (estado final propio). `vencida` y `plazo` solo purgan evidencia (la
    # incidencia sigue siendo confirmada o abierta); `confirmada` NO borra nada en Odoo (la copia se queda: solo se borro el original).
    _FINAL_POR_MOTIVO = {"descartada": "descartada", "archivada": "archivada_sin_revisar"}
    _MOTIVOS_PURGA = ("descartada", "archivada", "vencida", "plazo")

    @api.model
    def reaplicar_desde_libro(self, entradas):
        """Tras restaurar una copia anterior a un borrado, vuelve a aplicar lo que el libro EXTERNO del conector dice que ya se borro, para
        que la evidencia descartada, archivada o vencida no reaparezca (R12, PT-PRI-04).

        entradas = lista de {incidencia_id|None, frigate_id, motivo, estado_final, resultado}. Solo se usan las de resultado ejecutada,
        ya_inexistente o migrado (una `fallida` deja el original vivo y no se reaplica). Por entrada: borra la evidencia de Odoo, fija el
        estado final (solo descartada/archivada_sin_revisar y solo si la incidencia sigue abierta) y recrea la orden si falta.
        Idempotente. Ignora (y lo informa) las incidencias que no existen en la copia; si la incidencia existe pero su frigate_id NO es el
        del libro (un id reutilizado de otra base) NO la toca ('discordantes'). Una incidencia ya confirmada no se descarta ni se archiva
        ('conflictos'). Solo el servidor (env.su: `odoo shell`): un llamador de JSON-2 o del ORM recibe AccessError, el bot incluido."""
        if not self.env.su:
            raise AccessError("La reaplicacion desde el libro solo la ejecuta el servidor (restore.sh con odoo shell).")
        if not isinstance(entradas, list):
            raise UserError("entradas debe ser una lista")
        S = ctx_limpio(self)      # sin .sudo(): la guarda `env.su` de arriba ya garantiza el entorno del servidor (F-4: un sudo() menos que justificar)
        Inc = S.env["condo.incidencia"]
        res = {"incidencias": 0, "evidencia_borrada": 0, "estados_fijados": 0, "ordenes_creadas": 0, "ignoradas": [],
               "discordantes": [], "conflictos": [], "sin_efecto": 0, "errores": []}
        tocadas = set()
        for i, e in enumerate(entradas):
            try:
                with self.env.cr.savepoint():
                    self._reaplica_una(S, Inc, e, res, tocadas)
            except Exception as ex:      # una entrada mala no impide reaplicar las demas, pero se informa y restore.sh falla cerrado
                _logger.exception("condo reaplicar_desde_libro: entrada %d", i)
                res["errores"].append("entrada %d: %s" % (i, type(ex).__name__))
        res["incidencias"] = len(tocadas)
        return res

    @api.model
    def _reaplica_una(self, S, Inc, e, res, tocadas):
        if not isinstance(e, dict):
            raise UserError("entrada no es objeto")
        if e.get("resultado") not in ("ejecutada", "ya_inexistente", "migrado"):
            res["sin_efecto"] += 1
            return
        fid = e.get("frigate_id")
        if not isinstance(fid, str) or not ID_VALIDO.fullmatch(fid) or ".." in fid:
            raise UserError("frigate_id invalido")
        motivo = e.get("motivo")
        if not isinstance(motivo, str) or motivo not in self._MOTIVOS_PURGA + ("confirmada",):      # F-2: lista cerrada; otro valor no purga nada
            raise UserError("motivo no permitido")
        if motivo == "confirmada":      # el original se borro tras copiar el clip a Odoo: nada que borrar en Odoo
            res["sin_efecto"] += 1
            return
        inc_id = e.get("incidencia_id")
        if inc_id is None:
            incs = Inc.search([("frigate_id", "=", fid)])
            if not incs:
                res["ignoradas"].append(fid)
        else:
            if isinstance(inc_id, bool) or not isinstance(inc_id, int):
                raise UserError("incidencia_id invalido")
            inc = Inc.browse(inc_id).exists()
            if not inc:
                res["ignoradas"].append(inc_id)
                return
            if inc.frigate_id != fid:
                res["discordantes"].append(inc_id)
                return
            incs = inc
        final = self._FINAL_POR_MOTIVO.get(motivo)
        for inc in incs:
            if final and inc.estado not in ABIERTAS and inc.estado != final:
                res["conflictos"].append(inc.id)      # p. ej. confirmada: el libro dice descartada; no se pisa una decision posterior
                continue
            cambio = False
            if inc.evidencia_ids:
                res["evidencia_borrada"] += len(inc.evidencia_ids)
                inc.evidencia_ids.unlink()
                cambio = True
            if not inc.sin_foto:
                inc.write({"sin_foto": True})
            if final and inc.estado != final:
                self._fija_estado_final(inc, final)
                res["estados_fijados"] += 1
                cambio = True
            if motivo in self._MOTIVOS_PURGA:
                antes = self.search_count([("incidencia_id", "=", inc.id), ("motivo", "=", motivo)])
                self._crea_orden_para(inc, motivo)
                if not antes:
                    res["ordenes_creadas"] += 1
                    cambio = True
            if cambio:
                tocadas.add(inc.id)

    @api.model
    def _fija_estado_final(self, inc, final):
        """Salto de estado de RESTAURACION: no pasa por las transiciones del Revisor (el que descarto o archivo fue otro, antes de la copia).
        Queda en el historial de transiciones y en el chatter."""
        antes = inc.estado
        vals = {"estado": final}
        if final == "archivada_sin_revisar":
            vals["fecha_archivo"] = fields.Datetime.now()
        models.Model.write(inc, vals)
        self.env["condo.incidencia.transicion"].sudo().create(
            {"incidencia_id": inc.id, "usuario_id": self.env.user.id, "de": antes, "a": final, "fecha": fields.Datetime.now()})
        inc.message_post(body="Restauracion de una copia: se reaplico desde el libro externo el estado final %s." % final,
                         message_type="notification", subtype_xmlid="mail.mt_note")
